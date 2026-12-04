"""Deep TradingView history via authenticated prodata websocket.

borsapy's get_history uses the free data cluster and a single create_series
call. Logged-in Pro sessions need prodata + request_more_data paging to reach
the same intraday depth the TradingView chart shows.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime
from typing import Any

import httpx
import pandas as pd

from app.config import TRADINGVIEW_SESSION_ID, TRADINGVIEW_SESSION_SIGN

logger = logging.getLogger(__name__)

OHLCV = ["Open", "High", "Low", "Close", "Volume"]

# App timeframe -> TradingView resolution string.
TV_RESOLUTIONS: dict[str, str] = {
    "1m": "1",
    "3m": "3",
    "5m": "5",
    "7m": "7",
    "10m": "10",
    "15m": "15",
    "30m": "30",
    "1h": "60",
    "60m": "60",
    "4h": "240",
    "1d": "1D",
    "1wk": "1W",
    "1w": "1W",
    "1mo": "1M",
}

_PRODATA_WS = "wss://prodata.tradingview.com/socket.io/websocket?type=chart"
_FREE_WS = "wss://data.tradingview.com/socket.io/websocket?type=chart"
_AUTH_PAGES = (
    "https://tr.tradingview.com/",
    "https://www.tradingview.com/",
    "https://es.tradingview.com/",
)


def resolve_tv_auth_token(
    session: str | None = None,
    session_sign: str | None = None,
) -> dict[str, Any] | None:
    """Pull auth_token + username from TV HTML using session cookies.

    www.tradingview.com often renders a Guest shell without auth_token; the
    locale hosts (tr/es) expose the real JWT for the same cookies.
    """
    sid = (session or TRADINGVIEW_SESSION_ID or "").strip()
    sign = (session_sign or TRADINGVIEW_SESSION_SIGN or "").strip()
    if not sid:
        return None
    cookies = f"sessionid={sid}"
    if sign:
        cookies += f"; sessionid_sign={sign}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Cookie": cookies,
    }
    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        for url in _AUTH_PAGES:
            try:
                response = client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                logger.warning("TV auth page %s failed: %s", url, exc)
                continue
            html = response.text or ""
            token_match = re.search(r'"auth_token"\s*:\s*"([^"]+)"', html)
            if not token_match:
                continue
            token = token_match.group(1)
            username_match = re.search(r'"username"\s*:\s*"([^"]+)"', html)
            username = username_match.group(1) if username_match else ""
            if not username or username.lower() == "guest":
                # Prefer a page that shows a real logged-in user.
                if "guest" in html.lower() and url.startswith("https://www."):
                    continue
            user_id = None
            id_match = re.search(r'"id"\s*:\s*(\d+)', html)
            if id_match:
                user_id = int(id_match.group(1))
            pro_match = re.search(r'"pro_plan"\s*:\s*"([^"]*)"', html)
            pro_plan = pro_match.group(1) if pro_match else ""
            return {
                "auth_token": token,
                "username": username,
                "id": user_id,
                "pro_plan": pro_plan,
                "session": sid,
                "session_sign": sign,
                "source": url,
            }
    return None


def apply_tradingview_auth_token() -> str | None:
    """Ensure borsapy holds a real JWT and points at the prodata cluster."""
    info = resolve_tv_auth_token()
    if not info or not info.get("auth_token"):
        return None
    try:
        import borsapy._providers.tradingview as tvmod

        creds = tvmod.get_tradingview_auth() or {}
        creds = dict(creds)
        creds["auth_token"] = info["auth_token"]
        creds["session"] = info.get("session") or creds.get("session")
        creds["session_sign"] = info.get("session_sign") or creds.get("session_sign")
        user = dict(creds.get("user") or {})
        user.update(
            {
                "auth_token": info["auth_token"],
                "username": info.get("username") or user.get("username"),
                "id": info.get("id") or user.get("id"),
                "pro_plan": info.get("pro_plan") or user.get("pro_plan"),
                "is_premium": bool(info.get("pro_plan") and info.get("pro_plan") != "free"),
            }
        )
        creds["user"] = user
        tvmod._auth_credentials = creds
        # Authenticated Pro sessions are rejected on the free cluster.
        tvmod.TradingViewProvider.WS_URL = (
            "wss://prodata.tradingview.com/socket.io/websocket"
        )
        # Native short resolutions borsapy does not map (defaults to 1D).
        tvmod.TradingViewProvider.TIMEFRAMES.update(
            {
                "3m": "3",
                "7m": "7",
                "10m": "10",
            }
        )
        logger.info(
            "TradingView JWT applied (%s via %s)",
            info.get("username") or "user",
            info.get("source"),
        )
        return str(info["auth_token"])
    except Exception as exc:
        logger.warning("Could not inject TradingView JWT: %s", exc)
        return info.get("auth_token")


def _istanbul_naive(df: pd.DataFrame) -> pd.DataFrame:
    work = df.copy()
    if work.index.tz is None:
        work.index = work.index.tz_localize("UTC")
    work.index = work.index.tz_convert("Europe/Istanbul").tz_localize(None)
    return work


def fetch_tv_ohlcv_deep(
    symbol: str,
    timeframe: str,
    *,
    exchange: str,
    start: datetime | pd.Timestamp | None = None,
    end: datetime | pd.Timestamp | None = None,
    first_bars: int = 5000,
    more_bars: int = 4000,
    max_rounds: int = 40,
) -> pd.DataFrame | None:
    """Download OHLCV by paging request_more_data until start is covered."""
    import websocket
    from borsapy._providers.tradingview import get_tradingview_provider

    clean = str(symbol or "").strip().upper()
    if ":" in clean:
        exchange, clean = clean.split(":", 1)
    resolution = TV_RESOLUTIONS.get((timeframe or "").strip().lower())
    if not resolution or not clean or not exchange:
        return None

    token = apply_tradingview_auth_token()
    if not token:
        # Fall back to whatever borsapy has (may be unauthorized).
        try:
            from borsapy._providers.tradingview import get_tradingview_auth

            creds = get_tradingview_auth() or {}
            token = creds.get("auth_token") or "unauthorized_user_token"
        except Exception:
            token = "unauthorized_user_token"

    provider = get_tradingview_provider()
    ws_url = _PRODATA_WS if token and token != "unauthorized_user_token" else _FREE_WS
    tv_symbol = f"{exchange}:{clean}"

    start_ts = pd.Timestamp(start) if start is not None else None
    end_ts = pd.Timestamp(end) if end is not None else None
    if start_ts is not None and start_ts.tzinfo is None:
        start_ts = start_ts.tz_localize("Europe/Istanbul")
    if end_ts is not None and end_ts.tzinfo is None:
        end_ts = end_ts.tz_localize("Europe/Istanbul")
    target_unix = int(start_ts.tz_convert("UTC").timestamp()) if start_ts is not None else None

    periods: dict[int, dict[str, float]] = {}
    error: str | None = None
    completed = 0
    chart_session = provider._generate_session_id("cs")
    lock = threading.Lock()

    def on_message(_ws, message):
        nonlocal completed, error
        for packet in provider._parse_packets(message):
            if not isinstance(packet, dict):
                continue
            method = packet.get("m")
            params = packet.get("p", [])
            if method == "timescale_update" and len(params) >= 2 and isinstance(params[1], dict):
                with lock:
                    for _key, series in params[1].items():
                        if not isinstance(series, dict):
                            continue
                        for candle in series.get("s", []) or []:
                            values = candle.get("v", [])
                            if len(values) < 5:
                                continue
                            ts = int(values[0])
                            periods[ts] = {
                                "Open": float(values[1]),
                                "High": float(values[2]),
                                "Low": float(values[3]),
                                "Close": float(values[4]),
                                "Volume": float(values[5]) if len(values) >= 6 else 0.0,
                            }
            elif method == "series_completed":
                completed += 1
            elif method in ("critical_error", "symbol_error", "protocol_error"):
                error = f"{method}:{params}"
            elif method == "redirect_to_pro":
                error = "redirect_to_pro"

    def on_open(ws):
        ws.send(provider._create_message("set_auth_token", [token]))
        ws.send(provider._create_message("chart_create_session", [chart_session, ""]))
        symbol_config = {
            "symbol": tv_symbol,
            "adjustment": "splits",
            "session": "regular",
        }
        ws.send(
            provider._create_message(
                "resolve_symbol",
                [
                    chart_session,
                    "ser_1",
                    f"={json.dumps(symbol_config, separators=(',', ':'))}",
                ],
            )
        )
        ws.send(
            provider._create_message(
                "create_series",
                [chart_session, "$prices", "s1", "ser_1", resolution, int(first_bars), ""],
            )
        )

    def on_error(_ws, err):
        nonlocal error
        if error is None:
            error = str(err)

    ws_app = websocket.WebSocketApp(
        ws_url,
        on_open=on_open,
        on_message=on_message,
        on_error=on_error,
        header={"Origin": "https://www.tradingview.com"},
    )
    thread = threading.Thread(target=ws_app.run_forever, daemon=True)
    thread.start()

    try:
        t0 = time.time()
        while completed < 1 and not error and (time.time() - t0) < 20:
            time.sleep(0.05)
        if error:
            logger.warning("TV deep history %s failed: %s", tv_symbol, error)
            return None
        if not periods:
            logger.warning("TV deep history %s returned no bars", tv_symbol)
            return None

        stagnant = 0
        for _round in range(max(0, int(max_rounds))):
            with lock:
                oldest = min(periods) if periods else None
                before_n = len(periods)
            if oldest is None:
                break
            if target_unix is not None and oldest <= target_unix:
                break
            before_completed = completed
            ws_app.send(
                provider._create_message(
                    "request_more_data",
                    [chart_session, "$prices", int(more_bars)],
                )
            )
            t0 = time.time()
            while completed <= before_completed and not error and (time.time() - t0) < 12:
                time.sleep(0.05)
            if error:
                logger.warning("TV deep history page %s: %s", tv_symbol, error)
                break
            with lock:
                oldest_after = min(periods) if periods else None
                after_n = len(periods)
            if (
                oldest_after is None
                or after_n <= before_n
                or oldest_after >= oldest - 60
            ):
                stagnant += 1
                if stagnant >= 2:
                    break
            else:
                stagnant = 0
            time.sleep(0.12)
    finally:
        try:
            ws_app.close()
        except Exception:
            pass
        thread.join(timeout=2)

    if not periods:
        return None

    frame = pd.DataFrame.from_dict(periods, orient="index")
    frame.index = pd.to_datetime(frame.index, unit="s", utc=True)
    frame = frame.sort_index()
    frame = _istanbul_naive(frame[OHLCV])
    if start_ts is not None:
        start_naive = start_ts.tz_convert("Europe/Istanbul").tz_localize(None)
        frame = frame[frame.index >= start_naive]
    if end_ts is not None:
        end_naive = end_ts.tz_convert("Europe/Istanbul").tz_localize(None)
        # Keep the full end day when only a date was given.
        if end_naive.hour == 0 and end_naive.minute == 0 and end_naive.second == 0:
            end_naive = end_naive + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
        frame = frame[frame.index <= end_naive]
    return frame if not frame.empty else None
