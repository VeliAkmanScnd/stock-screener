"""Use the last confirmed (closed) bar — skip the still-forming candle."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from app.services.ticker_format import is_bist_universe, is_fx_universe, is_viop_universe

# A 5m close can still be the last trade for a short while after the clock
# passes the boundary. Wait this long before treating that close as final.
BAR_SETTLE_SECONDS = 45

TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "7m": 420,
    "10m": 600,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "8h": 28800,
    "12h": 43200,
    "1d": 86400,
    "1wk": 7 * 86400,
}


def market_timezone(universe: str | None) -> str:
    u = (universe or "").lower()
    if is_bist_universe(u) or is_viop_universe(u) or is_fx_universe(u):
        return "Europe/Istanbul"
    if u in ("binance", "binance_spot", "crypto"):
        return "UTC"
    return "America/New_York"


def timeframe_seconds(timeframe: str) -> int:
    return TIMEFRAME_SECONDS.get((timeframe or "1d").strip().lower(), 86400)


def median_bar_seconds(index: Any) -> float | None:
    """Typical spacing between bars in seconds (median, so weekend gaps do not skew it)."""
    try:
        idx = pd.DatetimeIndex(index)
    except (TypeError, ValueError):
        return None
    if len(idx) < 3:
        return None
    steps = pd.Series(idx).diff().dropna().dt.total_seconds()
    steps = steps[steps > 0]
    if steps.empty:
        return None
    return float(steps.median())


def bar_spacing_matches(index: Any, timeframe: str | None) -> bool:
    """False when intraday bars arrive spaced like a longer timeframe (e.g. daily bars for a 3m request)."""
    secs = timeframe_seconds(timeframe or "1d")
    if secs >= 86400:
        return True
    step = median_bar_seconds(index)
    if step is None:
        return False
    return step <= secs * 1.5


def _to_market_ts(
    value: Any,
    *,
    universe: str | None = None,
) -> pd.Timestamp | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    try:
        ts = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if ts is pd.NaT:
        return None
    tz_name = market_timezone(universe)
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    if ts.tzinfo is None:
        try:
            ts = ts.tz_localize(tz)
        except Exception:
            ts = ts.tz_localize("UTC").tz_convert(tz)
    else:
        ts = ts.tz_convert(tz)
    return ts


def format_bar_label(
    value: Any,
    timeframe: str | None = None,
    *,
    universe: str | None = None,
) -> str | None:
    """Human label for the signal bar, e.g. '15:00 barı' or '07.10.2026 barı'."""
    ts = _to_market_ts(value, universe=universe)
    if ts is None:
        return None
    tf = (timeframe or "1d").strip().lower()
    secs = timeframe_seconds(tf)
    if secs < 86400:
        close_ts = ts + pd.Timedelta(seconds=secs)
        local = close_ts.to_pydatetime()
        now = datetime.now(tz=local.tzinfo)
        clock = local.strftime("%H:%M")
        if local.date() == now.date():
            return f"{clock} barı"
        return f"{local.strftime('%d.%m.%Y')} {clock} barı"
    local = ts.to_pydatetime()
    if tf in ("1wk", "1w", "week", "weekly"):
        return f"{local.strftime('%d.%m.%Y')} (haftalık) barı"
    return f"{local.strftime('%d.%m.%Y')} barı"


def signal_bar_fields(
    df: pd.DataFrame | None,
    timeframe: str | None = None,
    *,
    universe: str | None = None,
) -> dict[str, str]:
    """ISO + display fields for the last confirmed bar on ``df``."""
    if df is None or len(df) < 1:
        return {}
    ts = _to_market_ts(df.index[-1], universe=universe)
    if ts is None:
        return {}
    label = format_bar_label(ts, timeframe, universe=universe)
    out = {"bar_time": ts.isoformat()}
    if label:
        out["bar_label"] = label
    return out


def bar_close_age_seconds(
    value: Any,
    timeframe: str | None,
    *,
    universe: str | None = None,
    now: datetime | None = None,
) -> float | None:
    """Seconds between a bar's close and ``now`` (negative while the bar is open)."""
    ts = _to_market_ts(value, universe=universe)
    if ts is None:
        return None
    close_ts = ts + pd.Timedelta(seconds=timeframe_seconds(timeframe or "1d"))
    if now is None:
        now_ts = pd.Timestamp.now(tz=ts.tz)
    else:
        now_ts = pd.Timestamp(now)
        if now_ts.tzinfo is None:
            now_ts = now_ts.tz_localize(ts.tz)
    return float((now_ts - close_ts).total_seconds())


# Alarm sends only a bar whose close is at most this many bars old. A run that
# missed a bar still catches it on the next run; a bar from a previous session
# (weekend gap, stale feed) does not.
ALARM_MAX_BAR_AGE_BARS = 4


def seconds_until_bar_settled(
    timeframe: str,
    now: datetime | None = None,
) -> float:
    """Seconds to wait when ``now`` is still inside the post-close settle window."""
    secs = timeframe_seconds(timeframe)
    if secs <= 0 or secs >= 86400:
        return 0.0
    if now is None:
        now = datetime.now(ZoneInfo("Europe/Istanbul"))
    into = float(now.timestamp()) % secs
    if into < BAR_SETTLE_SECONDS:
        return BAR_SETTLE_SECONDS - into
    return 0.0


def drop_unclosed_bar(
    df: pd.DataFrame,
    timeframe: str,
    *,
    universe: str | None = None,
) -> pd.DataFrame:
    """Drop the last row when that candle has not finished yet."""
    if df is None or len(df) < 2:
        return df
    ts = pd.Timestamp(df.index[-1])
    hint = market_timezone(universe)
    if ts.tzinfo is None:
        try:
            ts = ts.tz_localize(hint)
        except Exception:
            ts = ts.tz_localize("UTC")
    now = pd.Timestamp.now(tz=ts.tz)
    close_at = ts + pd.Timedelta(seconds=timeframe_seconds(timeframe))
    if now + pd.Timedelta(seconds=5) < close_at:
        return df.iloc[:-1]
    return df
