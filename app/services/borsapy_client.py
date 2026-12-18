"""borsapy batch OHLCV for BIST (optional TradingView live via session cookies)."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

import pandas as pd

from app.config import TRADINGVIEW_SESSION_ID, TRADINGVIEW_SESSION_SIGN
from app.services.batch_data import RESAMPLED_SOURCE_PERIOD, RESAMPLED_TIMEFRAMES, _resample_ohlcv
from app.services.data_fetcher import INTRADAY_MIN_BARS, INTRADAY_PERIOD, INTRADAY_TIMEFRAMES
from app.services.ticker_format import clean_bist_symbol

logger = logging.getLogger(__name__)

OHLCV_COLS = ["Open", "High", "Low", "Close", "Volume"]
# One symbol per task so a finished contract can be scanned immediately.
# Four sockets is the rate TradingView accepts; a fifth handshake returns 429.
BORSA_PY_CHUNK_SIZE = 1
BORSA_PY_WORKERS = 4
_TV_SLOTS = threading.Semaphore(BORSA_PY_WORKERS)
_flight_lock = threading.Lock()
_flights: dict[tuple, dict] = {}
# 15m/30m are built from 5m. 40 calendar days is enough for the strong-fresh
# lookback and is much smaller than a 60d cold download of the whole board.
_RESAMPLE_SOURCE_PERIOD = "40d"
_tv_auth_applied = False


def is_borsapy_available() -> bool:
    try:
        import borsapy  # noqa: F401

        return True
    except ImportError:
        return False


def tradingview_auth_configured() -> bool:
    return bool(TRADINGVIEW_SESSION_ID and TRADINGVIEW_SESSION_SIGN)


def ensure_tradingview_auth() -> bool:
    """Apply TV session cookies once per process (enables live BIST on borsapy)."""
    global _tv_auth_applied
    if _tv_auth_applied or not tradingview_auth_configured():
        return tradingview_auth_configured()
    try:
        import inspect

        import borsapy as bp

        params = inspect.signature(bp.set_tradingview_auth).parameters
        kwargs = {}
        if "session" in params:
            kwargs["session"] = TRADINGVIEW_SESSION_ID
        elif "session_id" in params:
            kwargs["session_id"] = TRADINGVIEW_SESSION_ID
        if "session_sign" in params:
            kwargs["session_sign"] = TRADINGVIEW_SESSION_SIGN
        bp.set_tradingview_auth(**kwargs)
        # borsapy validates session against www.tradingview.com, which often
        # returns a Guest shell without auth_token. Locale pages expose the JWT.
        from app.services.tv_history import apply_tradingview_auth_token

        token = apply_tradingview_auth_token()
        _tv_auth_applied = True
        if token:
            logger.info("borsapy TradingView auth applied with JWT (prodata)")
        else:
            logger.warning(
                "borsapy TradingView session set but JWT missing; "
                "intraday history will stay on the free-cluster depth"
            )
        return True
    except Exception as exc:
        logger.warning("borsapy TradingView auth failed: %s", exc)
        return False


def _to_naive_ts(value: Any) -> pd.Timestamp:
    """Drop/convert tz so chunk window compares never mix naive vs aware."""
    ts = pd.Timestamp(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts


def _normalize_frame(df: pd.DataFrame) -> pd.DataFrame | None:
    if df is None or df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        return None
    work = df.rename(columns=str.title)
    if not set(OHLCV_COLS).issubset(work.columns):
        return None
    out = work[OHLCV_COLS].dropna(how="all")
    if work.index.tz is not None:
        out = out.copy()
        # Keep wall-clock labels; US/TV often returns exchange-local tz.
        out.index = out.index.tz_localize(None)
    return out if len(out) >= 10 else None


def _split_download(data: pd.DataFrame, symbols: list[str]) -> dict[str, pd.DataFrame]:
    out: dict[str, pd.DataFrame] = {}
    if data is None or data.empty:
        return out

    if isinstance(data.columns, pd.MultiIndex):
        level0 = {str(x) for x in data.columns.get_level_values(0)}
        for sym in symbols:
            code = clean_bist_symbol(sym) or str(sym).strip()
            want_continuous = code.endswith("1!")
            aliases = [code, str(sym).strip()]
            if want_continuous:
                # Never match cash dayanak (TOASO) when requesting TOASO1!
                aliases.append(code.upper())
            else:
                aliases.extend(
                    [
                        code.replace("1!", ""),
                        f"{code}1!" if not code.endswith("1!") else code,
                    ]
                )
            hit = next((a for a in aliases if a and a in level0), None)
            if not hit:
                # Case-insensitive continuous match
                if want_continuous:
                    hit = next(
                        (a for a in level0 if str(a).upper() == code.upper()),
                        None,
                    )
            if not hit:
                continue
            try:
                sub = data.xs(hit, axis=1, level=0, drop_level=True)
                frame = _normalize_frame(sub)
                if frame is not None:
                    out[code] = frame
            except (KeyError, ValueError):
                continue
    else:
        frame = _normalize_frame(data)
        if frame is not None and len(symbols) == 1:
            key = clean_bist_symbol(symbols[0]) or str(symbols[0]).strip()
            out[key] = frame
    return out


def _period_interval(timeframe: str) -> tuple[str, str, str | None]:
    """Return (period, download interval, resample rule or None).

    Native 15m and 30m bars from borsapy can drop a wick that the 5m series
    still has. OZKGY 2026-10-08 10:00 is high 12.01 on 15m and 12.08 on 5m,
    which is the strong high on the chart. Build those bars from 5m.
    """
    resample_rule = RESAMPLED_TIMEFRAMES.get(timeframe)
    if resample_rule:
        return RESAMPLED_SOURCE_PERIOD, "1h", resample_rule
    if timeframe == "15m":
        return _RESAMPLE_SOURCE_PERIOD, "5m", "15min"
    if timeframe == "30m":
        return _RESAMPLE_SOURCE_PERIOD, "5m", "30min"
    if timeframe in INTRADAY_TIMEFRAMES:
        return INTRADAY_PERIOD, timeframe, None
    if timeframe == "1d":
        return "1y", "1d", None
    if timeframe == "1wk":
        return "2y", "1wk", None
    if timeframe == "1mo":
        return "5y", "1mo", None
    return INTRADAY_PERIOD, timeframe, None


def fetch_ohlcv_batch_borsapy(
    symbols: list[str],
    timeframe: str,
    on_progress: Callable[[int, int, str], None] | None = None,
    progress_offset: int = 0,
    progress_total: int | None = None,
    on_frames: Callable[[dict[str, pd.DataFrame]], None] | None = None,
) -> dict[str, pd.DataFrame]:
    if not is_borsapy_available():
        raise ImportError("borsapy yüklü değil — pip install borsapy")

    import borsapy as bp

    ensure_tradingview_auth()

    clean_syms = [clean_bist_symbol(s) for s in symbols if clean_bist_symbol(s)]
    if not clean_syms:
        return {}

    period, interval, resample_rule = _period_interval(timeframe)
    min_bars = INTRADAY_MIN_BARS if timeframe in INTRADAY_TIMEFRAMES or resample_rule else 30
    namespace = (
        "bp_viop"
        if clean_syms and all(s.endswith("1!") for s in clean_syms)
        else "bp_bist"
    )
    # Don't reuse 15m/30m files built from the native feed; those highs are short.
    if interval == "5m" and timeframe in ("15m", "30m"):
        namespace = f"{namespace}_m5"

    wait = 0.0
    if timeframe in INTRADAY_TIMEFRAMES or resample_rule:
        from app.services.bar_close import seconds_until_bar_settled

        wait = seconds_until_bar_settled(timeframe)
    if wait > 0:
        logger.info("Waiting %.0fs for the %s bar to settle", wait, timeframe)
        time.sleep(wait)
    asof = pd.Timestamp.now(tz="Europe/Istanbul")

    def _download_chunk(chunk: list[str], use_period: str) -> dict[str, pd.DataFrame]:
        with _TV_SLOTS:
            raw = bp.download(
                chunk,
                period=use_period,
                interval=interval,
                group_by="ticker",
                progress=False,
            )
        chunk_frames = _split_download(raw, chunk)
        if not resample_rule:
            return chunk_frames
        out: dict[str, pd.DataFrame] = {}
        for sym, frame in chunk_frames.items():
            resampled = _resample_ohlcv(frame, resample_rule, asof=asof)
            if resampled is not None:
                out[sym] = resampled
        return out

    def fetch_period(
        batch: list[str],
        use_period: str,
        offset: int,
        total: int,
        on_chunk: Callable[[dict[str, pd.DataFrame]], None] | None = None,
    ) -> dict[str, pd.DataFrame]:
        chunks = [
            batch[i : i + BORSA_PY_CHUNK_SIZE]
            for i in range(0, len(batch), BORSA_PY_CHUNK_SIZE)
        ]
        frames: dict[str, pd.DataFrame] = {}
        if not chunks:
            return frames
        done = offset
        workers = 1 if len(chunks) == 1 else min(BORSA_PY_WORKERS, len(chunks))

        def _one(chunk: list[str]) -> tuple[list[str], dict[str, pd.DataFrame], Exception | None]:
            try:
                return chunk, _download_chunk(chunk, use_period), None
            except Exception as exc:
                return chunk, {}, exc

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_one, chunk) for chunk in chunks]
            for fut in as_completed(futures):
                chunk, built, exc = fut.result()
                if exc is not None:
                    logger.warning("borsapy chunk failed (%s): %s", chunk[:3], exc)
                elif built:
                    frames.update(built)
                    if on_chunk:
                        try:
                            on_chunk(built)
                        except Exception:
                            logger.exception("OHLCV chunk callback failed")
                done += len(chunk)
                if on_progress:
                    label = chunk[-1] if chunk else ""
                    on_progress(min(done, total), total, label)
        return frames

    from app.services.ohlcv_store import cached_ohlcv_batch

    flight_key = (namespace, timeframe, tuple(sorted(clean_syms)))
    with _flight_lock:
        flight = _flights.get(flight_key)
        if flight is None:
            flight = {"event": threading.Event(), "box": {}}
            _flights[flight_key] = flight
            leader = True
        else:
            leader = False
    if not leader:
        flight["event"].wait()
        if flight["box"].get("error") is not None:
            raise flight["box"]["error"]
        frames = flight["box"].get("frames") or {}
        return {sym: frame.copy() for sym, frame in frames.items()}

    try:
        frames = cached_ohlcv_batch(
            namespace=namespace,
            timeframe=timeframe,
            symbols=clean_syms,
            min_bars=min_bars,
            full_period=period,
            fetch_period=fetch_period,
            on_progress=on_progress,
            progress_offset=progress_offset,
            progress_total=progress_total,
            on_frames=on_frames,
        )
        flight["box"]["frames"] = frames
        return frames
    except Exception as exc:
        flight["box"]["error"] = exc
        raise
    finally:
        flight["event"].set()
        with _flight_lock:
            _flights.pop(flight_key, None)


BACKTEST_PERIODS: dict[str, tuple[int, str]] = {
    # ui value -> (target calendar days, borsapy period)
    "40d": (40, "90d"),
    "60d": (60, "90d"),
    "90d": (90, "3mo"),
    "6mo": (183, "6mo"),
    "8mo": (244, "1y"),
    "13mo": (400, "2y"),
    "2y": (730, "2y"),
}


def backtest_period_days(period: str) -> int:
    if period in BACKTEST_PERIODS:
        return BACKTEST_PERIODS[period][0]
    return 60


def _borsapy_backtest_period(period: str) -> str:
    if period in BACKTEST_PERIODS:
        return BACKTEST_PERIODS[period][1]
    return period or "90d"


def _frame_span_days(df: pd.DataFrame) -> int:
    if df is None or df.empty:
        return 0
    start = df.index[0]
    end = df.index[-1]
    try:
        return max(0, int((end - start).days))
    except Exception:
        return 0


def coverage_ok(period: str, span_days: int, *, ratio: float = 0.85) -> bool:
    want = backtest_period_days(period)
    if want <= 0:
        return True
    return int(span_days or 0) >= int(want * ratio)


def scan_range_text(start: Any = None, end: Any = None) -> str:
    """'02.11.2026 → 04.12.2026' for the bars that were actually scanned."""
    if start is None or end is None:
        return ""
    try:
        s = pd.Timestamp(start)
        e = pd.Timestamp(end)
    except Exception:
        return ""
    return f"{s.strftime('%d.%m.%Y')} → {e.strftime('%d.%m.%Y')}"


def coverage_note(
    timeframe: str,
    period: str,
    span_days: int,
    *,
    start: Any = None,
    end: Any = None,
) -> str:
    """Say which dates were scanned when the feed is shorter than the selected period."""
    want = backtest_period_days(period)
    got = int(span_days or 0)
    if coverage_ok(period, got):
        return ""
    want_mo = max(1, round(want / 30.5))
    got_mo = max(0, round(got / 30.5, 1))
    range_bit = ""
    requested_bit = ""
    rng = scan_range_text(start, end)
    if rng:
        range_bit = f" Taranabilen aralık: {rng}."
        try:
            e = pd.Timestamp(end)
            asked = e - pd.Timedelta(days=want)
            requested_bit = f" İstenen başlangıç: {asked.strftime('%d.%m.%Y')}."
        except Exception:
            requested_bit = ""
    base = (
        f"Uyarı: {period} (~{want} gün / ~{want_mo} ay) istendi, TradingView yalnız "
        f"~{got} gün (~{got_mo} ay) verdi.{requested_bit}{range_bit}"
    )
    if timeframe == "15m":
        return (
            f"{base} Bu kontratta 15m geçmişi TV tarafında kısa; 13 ay için 30m kullanın "
            "veya sonuçları gelen from/to aralığıyla okuyun."
        )
    return base


# One TV history call is bar-capped (~5–10k). 15m VIOP ~32 bars/day → ~8 months
# in a single shot. Page backward with start/end so tester matches the TV chart.
_CHUNK_CALENDAR_DAYS = {
    "1m": 7,
    "3m": 35,
    "5m": 50,
    "15m": 140,
    "30m": 260,
    "1h": 400,
}
_CHUNK_OVERLAP_DAYS = 3


def backtest_chunk_windows(
    start: pd.Timestamp,
    end: pd.Timestamp,
    chunk_days: int,
    overlap_days: int = _CHUNK_OVERLAP_DAYS,
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """Newest-first windows covering [start, end]."""
    if end <= start or chunk_days <= 0:
        return [(start, end)] if end > start else []
    windows: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    cursor = pd.Timestamp(end)
    floor = pd.Timestamp(start)
    overlap = pd.Timedelta(days=max(0, overlap_days))
    guard = 0
    while cursor > floor and guard < 40:
        guard += 1
        w_end = cursor
        w_start = max(floor, w_end - pd.Timedelta(days=chunk_days))
        windows.append((w_start, w_end))
        if w_start <= floor:
            break
        cursor = w_start + overlap
        if cursor >= w_end:
            cursor = w_start
    return windows


def merge_ohlcv_parts(parts: list[pd.DataFrame]) -> pd.DataFrame | None:
    frames = [p for p in parts if p is not None and not p.empty]
    if not frames:
        return None
    out = pd.concat(frames)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return None if out.empty else out


def _backtest_attempts(timeframe: str, want_days: int) -> list[tuple[str, str | None]]:
    """Prefer 5m→15m/30m wicks for short windows; native bars for long history."""
    if timeframe == "15m":
        if want_days <= 75:
            return [("5m", "15min"), ("15m", None)]
        return [("15m", None)]
    if timeframe == "30m":
        if want_days <= 75:
            return [("5m", "30min"), ("30m", None)]
        return [("30m", None)]
    if timeframe == "1h":
        return [("1h", None)]
    if timeframe == "1d":
        return [("1d", None)]
    if timeframe == "5m":
        return [("5m", None)]
    if timeframe == "7m":
        return [("1m", "7min")]
    if timeframe == "10m":
        return [("5m", "10min")]
    return [(timeframe, None)]


def _backtest_tv_exchanges(market_key: str, raw_symbol: str) -> list[str]:
    """TV exchange candidates. borsapy.download defaults to BIST — US must pass NASDAQ/NYSE."""
    from app.services.ticker_format import us_tv_exchange

    if market_key == "bist":
        return ["BIST"]
    if market_key == "nasdaq":
        primary = us_tv_exchange(raw_symbol, "nasdaq")
        out = [primary]
        if primary != "NYSE":
            out.append("NYSE")
        return out
    if market_key == "nyse":
        return ["NYSE", "NASDAQ"]
    if market_key in ("sp500", "us"):
        primary = us_tv_exchange(raw_symbol, market_key)
        out = [primary]
        for alt in ("NASDAQ", "NYSE"):
            if alt not in out:
                out.append(alt)
        return out
    return ["BIST"]


def fetch_ohlcv_one_backtest(
    symbol: str,
    timeframe: str,
    period: str = "60d",
    *,
    market: str | None = None,
) -> pd.DataFrame | None:
    """Single-symbol TradingView OHLCV for optimizer (no live settle wait)."""
    if not is_borsapy_available():
        raise ImportError("borsapy yüklü değil — pip install borsapy")

    import borsapy as bp
    from borsapy._providers.tradingview import get_tradingview_provider

    from app.services.fx_data import fetch_ohlcv_one_fx_backtest, is_fx_pair
    from app.services.ticker_format import clean_us_symbol, to_viop_continuous_symbol

    ensure_tradingview_auth()
    raw = str(symbol or "").strip()
    if not raw:
        return None
    market_key = (market or "").strip().lower()
    if is_fx_pair(raw) or market_key == "fx":
        return fetch_ohlcv_one_fx_backtest(raw, timeframe, period=period)

    candidates: list[str] = []
    if market_key in ("bist", "nasdaq", "sp500", "nyse", "us"):
        # Hisse: asla VIOP sürekli (1!) adayına çevirme.
        if market_key == "bist":
            cash = clean_bist_symbol(raw)
        else:
            cash = clean_us_symbol(raw)
        if cash:
            candidates.append(cash)
    else:
        cont = to_viop_continuous_symbol(raw)
        if cont.endswith("1!"):
            candidates.append(cont)
        cash = clean_bist_symbol(raw)
        if cash and cash not in candidates and not cash.endswith("1!"):
            candidates.append(cash)
    if not candidates:
        candidates.append(raw.upper())

    exchanges = _backtest_tv_exchanges(market_key, raw)
    want_days = backtest_period_days(period)
    bp_period = _borsapy_backtest_period(period)
    attempts = _backtest_attempts(timeframe, want_days)
    asof = pd.Timestamp.now(tz="Europe/Istanbul")
    asof_naive = pd.Timestamp(asof)
    if asof_naive.tzinfo is not None:
        asof_naive = asof_naive.tz_convert("Europe/Istanbul").tz_localize(None)
    end = asof_naive.normalize() + pd.Timedelta(days=1)
    start = end - pd.Timedelta(days=want_days)
    last_error: Exception | None = None
    best: pd.DataFrame | None = None
    best_span = -1
    use_exchange_kw = market_key in ("nasdaq", "nyse", "sp500", "us")

    def _one_shot(
        ticker: str,
        interval: str,
        *,
        period_key: str | None = None,
        start_at=None,
        end_at=None,
        exchange: str = "BIST",
    ):
        # bp.download always resolves BIST:<ticker>. US cash needs an explicit exchange.
        if use_exchange_kw or exchange != "BIST":
            kwargs: dict = {
                "symbol": ticker,
                "interval": interval,
                "exchange": exchange,
            }
            if start_at is not None:
                kwargs["start"] = pd.Timestamp(start_at).to_pydatetime()
                kwargs["end"] = pd.Timestamp(end_at or end).to_pydatetime()
            else:
                kwargs["period"] = period_key or bp_period
            with _TV_SLOTS:
                frame = get_tradingview_provider().get_history(**kwargs)
            # Normalize early so chunk paging never compares tz-aware vs naive.
            return _normalize_frame(frame) if frame is not None else None

        kwargs = {
            "tickers": [ticker],
            "interval": interval,
            "group_by": "ticker",
            "progress": False,
        }
        if start_at is not None:
            kwargs["start"] = pd.Timestamp(start_at).strftime("%Y-%m-%d")
            kwargs["end"] = pd.Timestamp(end_at or end).strftime("%Y-%m-%d")
        else:
            kwargs["period"] = period_key or bp_period
        with _TV_SLOTS:
            raw_df = bp.download(**kwargs)
        frames = _split_download(raw_df, [ticker])
        frame = frames.get(ticker)
        if frame is None and frames:
            frame = next(iter(frames.values()))
        return frame

    def _chunked(ticker: str, interval: str, exchange: str):
        chunk_days = _CHUNK_CALENDAR_DAYS.get(interval, 0)
        # Prefer provider period first (avoids empty start/end pages on US equities).
        if use_exchange_kw:
            base = _one_shot(ticker, interval, period_key=bp_period, exchange=exchange)
            if base is not None and not getattr(base, "empty", True):
                span = _frame_span_days(base)
                if span >= min(want_days, 35):
                    return base
        if chunk_days <= 0 or want_days <= chunk_days:
            return _one_shot(ticker, interval, start_at=start, end_at=end, exchange=exchange)
        parts: list[pd.DataFrame] = []
        oldest_seen: pd.Timestamp | None = None
        stagnant = 0
        start_naive = _to_naive_ts(start)
        for w_start, w_end in backtest_chunk_windows(start, end, chunk_days):
            piece = _one_shot(
                ticker, interval, start_at=w_start, end_at=w_end, exchange=exchange
            )
            if piece is None or piece.empty:
                stagnant += 1
                if parts and stagnant >= 2:
                    break
                continue
            piece_oldest = _to_naive_ts(piece.index.min())
            # Drop clamped stubs that only repeat the already-known oldest edge
            # (TV often returns a few days at the history floor for older windows).
            if oldest_seen is not None and piece_oldest >= oldest_seen - pd.Timedelta(days=2):
                stagnant += 1
                if stagnant >= 2:
                    break
                continue
            stagnant = 0
            parts.append(piece)
            oldest_seen = piece_oldest if oldest_seen is None else min(oldest_seen, piece_oldest)
            if oldest_seen <= start_naive + pd.Timedelta(days=2):
                break
            time.sleep(0.15)
        merged = merge_ohlcv_parts(parts)
        if merged is not None:
            return merged
        return _one_shot(ticker, interval, period_key=bp_period, exchange=exchange)

    for ticker in candidates:
        for exchange in exchanges:
            for interval, resample_rule in attempts:
                try:
                    if resample_rule:
                        # 1m history is short per call, so page it like the native intervals.
                        if interval == "1m":
                            frame = _chunked(ticker, interval, exchange)
                        else:
                            frame = _one_shot(
                                ticker, interval, period_key=bp_period, exchange=exchange
                            )
                        if frame is not None:
                            frame = _resample_ohlcv(frame, resample_rule, asof=asof)
                    else:
                        frame = _chunked(ticker, interval, exchange)
                    norm = _normalize_frame(frame) if frame is not None else None
                    if norm is None or len(norm) < 30:
                        continue
                    from app.services.bar_close import bar_spacing_matches, median_bar_seconds

                    if not bar_spacing_matches(norm.index, timeframe):
                        logger.warning(
                            "backtest %s:%s %s: %s bar aralığı %s sn, istenen %s değil; atlandı",
                            exchange,
                            ticker,
                            timeframe,
                            interval,
                            round(median_bar_seconds(norm.index) or 0),
                            timeframe,
                        )
                        continue
                    span = _frame_span_days(norm)
                    # Short windows: keep 5m-resampled bars when they cover the ask.
                    if resample_rule and span >= min(want_days, 35):
                        return norm
                    if span > best_span:
                        best = norm
                        best_span = span
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "backtest download %s:%s %s %s failed: %s",
                        exchange,
                        ticker,
                        timeframe,
                        interval,
                        exc,
                    )
            if best is not None and best_span >= min(want_days, 35):
                return best
    if best is not None:
        return best
    if last_error:
        logger.warning("backtest OHLCV empty for %s: %s", raw, last_error)
    return None
