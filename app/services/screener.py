"""Screening engine: batch data + built-in filters + Pine AL."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from app.config import MAX_SYMBOLS_PER_SCAN
from app.services.bar_close import drop_unclosed_bar
from app.services.batch_data import fetch_ohlcv_batch, sum_volume_window, validate_active
from app.services.data_fetcher import get_universe_symbols, parse_symbol_list
from app.services.ticker_format import is_bist_universe, is_binance_universe, is_viop_universe
from app.services.indicators import build_indicator_frame, crossover, ema
from app.services.market_caps import fetch_market_caps
from app.services.pine_evaluator import PineEvalError, evaluate_pine_al
from app.utils.json_safe import json_safe

logger = logging.getLogger(__name__)


@dataclass
class FilterRule:
    id: str
    enabled: bool = True
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class ScanRequest:
    symbols: list[str] | None = None
    universe: str = "sp500"
    custom_symbols: str = ""
    custom_source_universe: str | None = None
    timeframe: str = "1d"
    filters: list[FilterRule] = field(default_factory=list)
    pine_script_id: int | None = None
    pine_condition: str | None = None
    require_pine_al: bool = False
    pine_input_overrides: dict[str, Any] = field(default_factory=dict)
    max_symbols: int = MAX_SYMBOLS_PER_SCAN
    bist_data_provider: str | None = None
    # Scheduled alarms only. bar_marks_in: symbol -> last evaluated bar (ISO).
    # bar_marks_out is filled with symbol -> last closed bar after the run.
    # Setting bar_marks_out turns on catch-up evaluation and the stale-bar gate.
    bar_marks_in: dict[str, str] | None = None
    bar_marks_out: dict[str, str] | None = None


@dataclass
class ScanResult:
    symbol: str
    price: float
    signals: dict[str, Any]
    matched: bool


@dataclass
class ScanStats:
    requested: int = 0
    downloaded: int = 0
    skipped_inactive: int = 0
    scanned: int = 0
    matched: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)


def _last(series: pd.Series) -> float:
    v = series.iloc[-1]
    return float(v) if pd.notna(v) else float("nan")


def _filter_enabled(filters: list[FilterRule], fid: str) -> bool:
    return any(f.enabled and f.id == fid for f in filters)


def apply_builtin_filters(
    df: pd.DataFrame,
    filters: list[FilterRule],
    *,
    timeframe: str,
    market_cap: float | None = None,
    market_universe: str = "sp500",
) -> tuple[bool, dict[str, Any]]:
    signals: dict[str, Any] = {}
    c = df["Close"]

    for f in filters:
        if not f.enabled:
            continue

        fid = f.id
        p = f.params

        if fid == "market_cap_min":
            default_min = (
                10_000_000_000
                if is_bist_universe(market_universe) or is_viop_universe(market_universe)
                else 300_000_000
            )
            min_val = float(p.get("min_usd", default_min))
            currency = (
                "TRY"
                if is_bist_universe(market_universe) or is_viop_universe(market_universe)
                else "USD"
            )
            signals["market_cap"] = market_cap
            signals["market_cap_currency"] = currency
            signals["market_cap_min"] = min_val
            if market_cap is None or market_cap < min_val:
                return False, signals

        elif fid == "volume_window_min":
            minutes = int(p.get("minutes", 240))
            min_vol = float(p.get("min_volume", 10000))
            vol = sum_volume_window(df, timeframe, minutes)
            signals["volume_window"] = vol
            signals["volume_window_minutes"] = minutes
            if vol < min_vol:
                return False, signals

        elif fid == "open_gap_min":
            min_pct = float(p.get("min_pct", 1.0))
            if len(df) < 2:
                return False, signals
            prev_close = df["Close"].iloc[-2]
            curr_open = df["Open"].iloc[-1]
            if pd.isna(prev_close) or pd.isna(curr_open) or not float(prev_close):
                return False, signals
            gap_pct = (float(curr_open) - float(prev_close)) / float(prev_close) * 100
            signals["open_gap_pct"] = round(gap_pct, 2)
            signals["open_gap_min_pct"] = min_pct
            if gap_pct <= min_pct:
                return False, signals

        elif fid == "ema_cross":
            fast = int(p.get("fast", 9))
            slow = int(p.get("slow", 21))
            ef = ema(c, fast)
            es = ema(c, slow)
            ok = bool(crossover(ef, es).iloc[-1])
            signals[f"ema_{fast}_{slow}_cross"] = ok
            if not ok:
                return False, signals

        elif fid == "price_above_ema":
            period = int(p.get("period", 50))
            col = f"ema_{period}"
            if col not in df.columns:
                return False, signals
            ok = bool(c.iloc[-1] > df[col].iloc[-1])
            signals[f"price_above_ema_{period}"] = ok
            if not ok:
                return False, signals

        elif fid == "rsi_range":
            lo, hi = float(p.get("min", 30)), float(p.get("max", 70))
            r = _last(df["rsi_14"])
            signals["rsi_14"] = r
            if not (lo <= r <= hi):
                return False, signals

        elif fid == "rsi_oversold_bounce":
            thresh = float(p.get("threshold", 30))
            r_now, r_prev = df["rsi_14"].iloc[-1], df["rsi_14"].iloc[-2]
            ok = bool(r_prev < thresh <= r_now)
            signals["rsi_bounce"] = ok
            if not ok:
                return False, signals

        elif fid == "adx_trend":
            min_adx = float(p.get("min", 25))
            a = _last(df["adx_14"])
            signals["adx_14"] = a
            if a < min_adx:
                return False, signals

        elif fid == "cci_range":
            lo, hi = float(p.get("min", -100)), float(p.get("max", 100))
            v = _last(df["cci_20"])
            signals["cci_20"] = v
            if not (lo <= v <= hi):
                return False, signals

        elif fid == "momentum_positive":
            m = _last(df["mom_10"])
            signals["mom_10"] = m
            if m <= 0:
                return False, signals

        elif fid == "price_above_alma":
            period = int(p.get("period", 9))
            if f"alma_{period}" in df.columns:
                alma_line = df[f"alma_{period}"]
            else:
                from app.services.indicators import alma

                alma_line = alma(c, period)
            ok = bool(c.iloc[-1] > alma_line.iloc[-1])
            signals[f"price_above_alma_{period}"] = ok
            if not ok:
                return False, signals

        elif fid == "alma_cross":
            fast = int(p.get("fast", 9))
            slow = int(p.get("slow", 21))
            af = df[f"alma_{fast}"] if f"alma_{fast}" in df.columns else df["alma_9"]
            if slow == 21:
                als = df["alma_21"]
            else:
                from app.services.indicators import alma

                als = alma(c, slow)
            ok = bool(crossover(af, als).iloc[-1])
            signals["alma_cross"] = ok
            if not ok:
                return False, signals

        elif fid == "atr_expansion":
            min_ratio = float(p.get("min_ratio", 1.1))
            atr_s = df["atr_14"]
            ratio = atr_s.iloc[-1] / atr_s.iloc[-6] if atr_s.iloc[-6] else 0
            signals["atr_ratio"] = float(ratio)
            if ratio < min_ratio:
                return False, signals

    return True, signals


def scan_market_universe(req: ScanRequest) -> str:
    """Market used for OHLCV/tickers when universe is custom."""
    u = (req.universe or "sp500").lower()
    if u == "custom" and req.custom_source_universe:
        return req.custom_source_universe.lower()
    return u


def resolve_symbols(req: ScanRequest) -> list[str]:
    if req.symbols:
        syms = req.symbols
    elif req.universe == "custom" and req.custom_symbols:
        syms = parse_symbol_list(req.custom_symbols, scan_market_universe(req))
    else:
        syms = get_universe_symbols(req.universe)

    return syms[: req.max_symbols]


def _engine_direction_hit(signals: dict[str, Any], pine_source: str | None) -> bool:
    """True when a dedicated engine left an explicit AL/SAT (or known) hit flag."""
    if signals.get("bag_buy") or signals.get("bag_sell"):
        return True
    if signals.get("alma_iu_buy") or signals.get("alma_iu_sell"):
        return True
    if signals.get("market_bias_buy") or signals.get("market_bias_sell"):
        return True
    if signals.get("bias_ts_buy") or signals.get("bias_ts_sell"):
        return True
    if signals.get("guven_buy") or signals.get("guven_sell"):
        return True
    if signals.get("strong_buy") or signals.get("strong_sell"):
        return True
    if signals.get("merged_triple_buy"):
        return True
    if signals.get("first_green_bar"):
        return True
    if pine_source in (
        "alma_iu",
        "bias_alma_guven",
        "market_bias",
        "bias_ts",
        "guven_skoru",
        "strong_fresh",
        "merged_triple",
        "candle_green_first",
    ):
        return False
    # Generic Pine AL expression: pine_al alone is enough.
    return bool(signals.get("pine_al"))


def scan_dataframe(
    symbol: str,
    df: pd.DataFrame,
    req: ScanRequest,
    market_cap: float | None,
    pine_condition: str | None = None,
    pine_source: str | None = None,
    pine_code: str | None = None,
) -> ScanResult:
    market = scan_market_universe(req)
    df = drop_unclosed_bar(df, req.timeframe, universe=market)
    df = build_indicator_frame(df)
    from app.services.bar_close import signal_bar_fields

    has_filters = any(f.enabled for f in req.filters)
    matched, signals = (
        apply_builtin_filters(
            df,
            req.filters,
            timeframe=req.timeframe,
            market_cap=market_cap,
            market_universe=market,
        )
        if has_filters
        else (True, {})
    )
    signals.update(signal_bar_fields(df, req.timeframe, universe=market))
    bar_shift = 0

    if market_cap is not None and "market_cap" not in signals:
        signals["market_cap"] = market_cap
        if is_bist_universe(market) or is_viop_universe(market):
            signals["market_cap_currency"] = "TRY"
        elif is_binance_universe(market):
            signals["market_cap_currency"] = "USD"
        else:
            signals["market_cap_currency"] = "USD"

    if req.pine_script_id and not pine_condition:
        matched = False
    elif pine_condition:
        try:
            overrides = req.pine_input_overrides or None
            if pine_source == "merged_triple" and pine_code:
                from app.services.pine_merged_triple import merged_triple_snapshot

                snap = merged_triple_snapshot(df, pine_code, overrides)
                signals.update(snap)
                pine_ok = bool(snap["merged_triple_buy"])
            elif pine_source == "alma_iu" and pine_code:
                from app.services.pine_alma_iu import alma_iu_params_from_script, alma_iu_snapshot

                snap = alma_iu_snapshot(df, **alma_iu_params_from_script(pine_code, overrides))
                shift = int(snap.pop("alma_iu_bar_shift", 0) or 0)
                signals.update(snap)
                pine_ok = bool(snap.get("pine_al"))
                if pine_ok and shift >= 1 and len(df) > shift:
                    bar_shift = shift
                    signals.update(
                        signal_bar_fields(df.iloc[:-shift], req.timeframe, universe=market)
                    )
            elif pine_source == "bias_alma_guven" and pine_code:
                from app.services.pine_bias_alma_guven import (
                    bag_params_from_script,
                    bag_snapshot,
                )

                snap = bag_snapshot(
                    df,
                    chart_tf=req.timeframe,
                    **bag_params_from_script(pine_code, overrides),
                )
                shift = int(snap.pop("bag_bar_shift", 0) or 0)
                signals.update(snap)
                pine_ok = bool(snap.get("pine_al"))
                if pine_ok and shift >= 1 and len(df) > shift:
                    bar_shift = shift
                    signals.update(
                        signal_bar_fields(df.iloc[:-shift], req.timeframe, universe=market)
                    )
            elif pine_source == "market_bias" and pine_code:
                from app.services.pine_market_bias import (
                    market_bias_params_from_script,
                    market_bias_snapshot,
                )

                snap = market_bias_snapshot(
                    df,
                    chart_tf=req.timeframe,
                    **market_bias_params_from_script(pine_code, overrides),
                )
                shift = int(snap.pop("market_bias_bar_shift", 0) or 0)
                signals.update(snap)
                pine_ok = bool(snap.get("pine_al"))
                if pine_ok and shift >= 1 and len(df) > shift:
                    bar_shift = shift
                    signals.update(
                        signal_bar_fields(df.iloc[:-shift], req.timeframe, universe=market)
                    )
                if pine_ok and req.bar_marks_out is not None:
                    from app.services.bar_close import (
                        ALARM_MAX_BAR_AGE_BARS,
                        bar_close_age_seconds,
                        timeframe_seconds,
                    )

                    age = bar_close_age_seconds(df.index[-1], req.timeframe, universe=market)
                    limit = ALARM_MAX_BAR_AGE_BARS * timeframe_seconds(req.timeframe)
                    if age is not None and age > limit:
                        pine_ok = False
                        signals["stale_bar"] = True
                        signals["stale_bar_age_min"] = round(age / 60.0, 1)
                        logger.info(
                            "Alarm skip %s: bar %s closed %.0f min ago (limit %.0f min)",
                            symbol,
                            df.index[-1],
                            age / 60.0,
                            limit / 60.0,
                        )
            elif pine_source == "bias_ts" and pine_code:
                from app.services.pine_bias_ts import bias_ts_params_from_script, bias_ts_snapshot

                snap = bias_ts_snapshot(
                    df,
                    chart_tf=req.timeframe,
                    **bias_ts_params_from_script(pine_code, overrides),
                )
                shift = int(snap.pop("bias_bar_shift", 0) or 0)
                signals.update(snap)
                pine_ok = bool(snap.get("pine_al"))
                if pine_ok and shift >= 1 and len(df) > shift:
                    bar_shift = shift
                    signals.update(
                        signal_bar_fields(df.iloc[:-shift], req.timeframe, universe=market)
                    )
            elif pine_source == "strong_fresh" and pine_code:
                from app.services.pine_strong_fresh import (
                    strong_fresh_params_from_script,
                    strong_fresh_snapshot,
                )

                snap = strong_fresh_snapshot(
                    df, **strong_fresh_params_from_script(pine_code, overrides)
                )
                shift = int(snap.pop("strong_bar_shift", 0) or 0)
                signals.update(snap)
                pine_ok = bool(snap.get("pine_al"))
                if pine_ok and shift == 1 and len(df) >= 2:
                    bar_shift = 1
                    signals.update(
                        signal_bar_fields(df.iloc[:-1], req.timeframe, universe=market)
                    )
            elif pine_source == "guven_skoru" and pine_code:
                from app.services.pine_guven_skoru import (
                    guven_params_from_script,
                    guven_snapshot,
                )

                snap = guven_snapshot(df, **guven_params_from_script(pine_code, overrides))
                shift = int(snap.pop("guven_bar_shift", 0) or 0)
                signals.update(snap)
                pine_ok = bool(snap.get("pine_al"))
                if pine_ok and shift >= 1 and len(df) > shift:
                    bar_shift = shift
                    signals.update(
                        signal_bar_fields(df.iloc[:-shift], req.timeframe, universe=market)
                    )
            elif pine_source == "candle_green_first" and pine_code:
                from app.services.pine_fibo import fibo_params_from_script, fibo_trend_snapshot

                snap = fibo_trend_snapshot(
                    df, **fibo_params_from_script(pine_code, overrides)
                )
                signals.update(snap)
                pine_ok = bool(snap["first_green_bar"])
            else:
                pine_ok = bool(
                    evaluate_pine_al(
                        df,
                        pine_condition,
                        source=pine_source,
                        pine_code=pine_code,
                        pine_input_overrides=overrides,
                    )
                )
                signals["pine_al"] = pine_ok
            if pine_source == "candle_green_first":
                signals["pine_al"] = pine_ok
                signals["pine_al_mode"] = "first_green_bar"
            if req.pine_script_id or req.require_pine_al:
                matched = bool(pine_ok)
            else:
                matched = (
                    pine_ok
                    if (req.require_pine_al and not has_filters)
                    else (matched and pine_ok)
                )
        except PineEvalError as e:
            signals["pine_al_error"] = str(e)
            matched = False

    # Open-board guard: last-bar AL floods had no engine buy/sell flag.
    if matched and (req.pine_script_id or pine_source):
        if not _engine_direction_hit(signals, pine_source):
            matched = False

    price = (
        _last(df["Close"].iloc[:-bar_shift])
        if bar_shift and len(df) > bar_shift
        else _last(df["Close"])
    )
    return ScanResult(
        symbol=symbol,
        price=price,
        signals=json_safe(signals),
        matched=bool(matched),
    )


def alarm_candidate_bars(
    index: pd.Index,
    since: str | None,
    max_bars: int,
) -> list[pd.Timestamp]:
    """Closed bars an alarm must score this run.

    First sight of a symbol: just the last closed bar. Otherwise every closed bar
    after the last one evaluated, capped at ``max_bars``. Older bars would fail
    the stale-bar gate anyway, so they are never scored.
    """
    if index is None or len(index) == 0:
        return []
    last = pd.Timestamp(index[-1])
    if since is None:
        return [last]
    since_ts = pd.Timestamp(since)
    if getattr(index, "tz", None) is not None and since_ts.tzinfo is None:
        since_ts = since_ts.tz_localize(index.tz)
    elif getattr(index, "tz", None) is None and since_ts.tzinfo is not None:
        since_ts = since_ts.tz_localize(None)
    recent = index[-max(1, int(max_bars)) :]
    return [pd.Timestamp(t) for t in recent if pd.Timestamp(t) > since_ts]


def _rows_for_symbol(
    sym: str,
    df: pd.DataFrame,
    req: ScanRequest,
    market_cap: float | None,
    pine_condition: str | None,
    pine_source: str | None,
    pine_code: str | None,
) -> list[ScanResult]:
    """Rows for one symbol. Plain scans get exactly one row, as before.

    Alarm market_bias runs score every candidate bar on the data available up
    to that bar, i.e. what a live scan would have seen then. A bar a run missed
    is therefore scored by the next run instead of being lost.
    """
    if req.bar_marks_out is None or pine_source != "market_bias" or not pine_code:
        return [
            scan_dataframe(sym, df, req, market_cap, pine_condition, pine_source, pine_code)
        ]

    from app.services.bar_close import ALARM_MAX_BAR_AGE_BARS, drop_unclosed_bar

    market = scan_market_universe(req)
    closed = drop_unclosed_bar(df, req.timeframe, universe=market)
    if closed is None or len(closed) == 0:
        return []
    req.bar_marks_out[sym] = pd.Timestamp(closed.index[-1]).isoformat()

    since_raw = (req.bar_marks_in or {}).get(sym)
    bars = alarm_candidate_bars(closed.index, since_raw, ALARM_MAX_BAR_AGE_BARS)
    rows: list[ScanResult] = []
    for ts in bars:
        prefix = closed.loc[:ts]
        rows.append(
            scan_dataframe(sym, prefix, req, market_cap, pine_condition, pine_source, pine_code)
        )
    return rows


def run_scan(
    req: ScanRequest,
    pine_condition: str | None = None,
    pine_source: str | None = None,
    pine_code: str | None = None,
    progress_callback: Callable[[str, int, int, str], None] | None = None,
    on_match: Callable[[ScanResult], None] | None = None,
) -> tuple[list[ScanResult], ScanStats]:
    def report(phase: str, done: int, total: int, detail: str = "") -> None:
        if progress_callback:
            progress_callback(phase, done, total, detail)

    symbols = resolve_symbols(req)
    stats = ScanStats(requested=len(symbols))

    market = scan_market_universe(req)

    def on_download(done: int, total: int, symbol: str) -> None:
        report("downloading", done, total, symbol)

    bist_provider = req.bist_data_provider if is_bist_universe(market) else None
    needs_cap = _filter_enabled(req.filters, "market_cap_min")
    caps = fetch_market_caps(list(symbols), market) if needs_cap else {}
    seen: set[str] = set()
    results: list[ScanResult] = []

    def _consume(frames: dict[str, pd.DataFrame]) -> None:
        for sym, df in frames.items():
            if sym in seen:
                continue
            try:
                ok, reason = validate_active(df, req.timeframe, market)
                if not ok:
                    seen.add(sym)
                    stats.skipped_inactive += 1
                    key = reason or "inactive"
                    stats.skip_reasons[key] = stats.skip_reasons.get(key, 0) + 1
                    continue
                rows = _rows_for_symbol(
                    sym,
                    df,
                    req,
                    caps.get(sym),
                    pine_condition,
                    pine_source,
                    pine_code,
                )
                seen.add(sym)
                stats.scanned += 1
                for row in rows:
                    if row.matched:
                        results.append(row)
                        stats.matched += 1
                        if on_match:
                            try:
                                on_match(row)
                            except Exception:
                                logger.exception("Scan match callback failed for %s", sym)
                report("scanning", stats.scanned, max(stats.scanned, len(symbols)), sym)
            except Exception:
                logger.exception("Scan failed for %s", sym)

    frames = fetch_ohlcv_batch(
        symbols,
        req.timeframe,
        market,
        on_progress=on_download,
        bist_provider=bist_provider,
        on_frames=_consume,
    )
    stats.downloaded = len(frames)
    _consume(frames)

    results.sort(key=lambda x: x.symbol)
    return results, stats
