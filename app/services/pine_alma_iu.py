"""ALMA_IU strategy — IU Smart Flow + ALMA percentile band entries.

Ports ``examples/alma_iu_322.pine`` for scan snapshots and tester backtests.
Entries require IU pulse + ALMA QB agreement; SL/TP from swing + RR.
"""

from __future__ import annotations

import re
from typing import Any

import numpy as np
import pandas as pd

from app.services.indicators import alma, atr, rsi
from app.services.pine_params import merge_pine_inputs

ALMA_IU_MARKER = "__ALMA_IU_LAST__"
ALMA_IU_SOURCE = "alma_iu"

_PIP = 0.01


def _parse_indicator_title(code: str) -> str:
    m = re.search(r'strategy\s*\(\s*"([^"]+)"', code, flags=re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r'indicator\s*\(\s*"([^"]+)"', code, flags=re.I)
    if m:
        return m.group(1).strip()
    return "ALMA_IU"


def is_alma_iu_script(code: str) -> bool:
    raw = re.sub(r"//.*?$", "", code, flags=re.MULTILINE)
    if ALMA_IU_MARKER in code:
        return True
    if re.search(r"\bALMA_IU\b", raw, flags=re.I) and re.search(
        r"\border_flow_score\b", raw
    ):
        return True
    if re.search(r"\bbuySig\b", raw) and re.search(r"\bsellSig\b", raw):
        if re.search(r"\bLong_C\b", raw) and re.search(r"\bShort_C\b", raw):
            if re.search(r"ta\.alma\s*\(", raw) and re.search(r"IU Smart Flow", code, flags=re.I):
                return True
    return False


def _as_int(val: Any, default: int) -> int:
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return default


def _as_float(val: Any, default: float) -> float:
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return default


def _as_bool(val: Any, default: bool) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    text = str(val).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return default


def alma_iu_params_from_script(pine_code: str, overrides: dict | None = None) -> dict:
    inputs = merge_pine_inputs(pine_code, overrides)
    extra = overrides or {}
    side = str(extra.get("scan_side") or inputs.get("scan_side") or "both").strip().lower()
    if side not in ("buy", "sell", "both"):
        side = "both"
    # Hisse variant is long-only in Pine (no short entries).
    is_hisse = "hisse" in _parse_indicator_title(pine_code).lower()
    sl_mode = str(inputs.get("sl_mode") or "Touch").strip().strip('"').strip("'")
    tp_mode = str(inputs.get("tp_mode") or "Touch").strip().strip('"').strip("'")
    return {
        "rr": max(0.1, _as_float(extra.get("rr") or inputs.get("rr"), 1.0)),
        "max_away_pips": max(0.0, _as_float(inputs.get("max_away_pips"), 0.0)),
        "swing_left": max(1, _as_int(inputs.get("swing_left"), 2)),
        "swing_right": max(1, _as_int(inputs.get("swing_right"), 2)),
        "swing_lookback": max(5, _as_int(inputs.get("swing_lookback"), 20)),
        "sl_buf_pips": max(0.0, _as_float(inputs.get("sl_buf_pips_in"), 0.0)),
        "max_stop_pips": max(0.0, _as_float(inputs.get("max_stop_pips"), 0.0)),
        "sl_mode": sl_mode or "Touch",
        "tp_mode": tp_mode or "Touch",
        "beyond_pts": max(0.0, _as_float(inputs.get("beyond_pts"), 0.0)),
        "raise_stop": _as_bool(inputs.get("raise_stop"), False),
        "rr_trigger": max(0.1, _as_float(inputs.get("rr_trigger"), 1.0)),
        "rr_lock": max(0.0, _as_float(inputs.get("rr_lock"), 0.5)),
        "trail_after": _as_bool(inputs.get("trail_after"), False),
        "rr_trail": max(0.1, _as_float(inputs.get("rr_trail"), 0.2)),
        "flatten": _as_bool(inputs.get("flatten"), False),
        "reverse_opp": _as_bool(
            extra.get("reverse_opp", extra.get("reverse_exit", inputs.get("reverse_opp"))),
            False,
        ),
        "alma_len": max(1, _as_int(extra.get("alma_len") or inputs.get("alma_len"), 24)),
        "alma_offset": _as_float(inputs.get("alma_offset"), 0.7),
        "alma_sigma": max(0.1, _as_float(inputs.get("alma_sigma"), 4.0)),
        "per_len": max(1, _as_int(extra.get("per_len") or inputs.get("per_len"), 21)),
        "med_len": max(1, _as_int(extra.get("med_len") or inputs.get("med_len"), 21)),
        "med_mult": max(0.1, _as_float(extra.get("med_mult") or inputs.get("med_mult"), 1.8)),
        "use_s1": _as_bool(inputs.get("use_s1"), True),
        "use_s2": _as_bool(inputs.get("use_s2"), True),
        "use_s3": _as_bool(inputs.get("use_s3"), False),
        "s1": str(inputs.get("s1") or "0000-0800").strip().strip('"').strip("'"),
        "s2": str(inputs.get("s2") or "0800-1700").strip().strip('"').strip("'"),
        "s3": str(inputs.get("s3") or "1700-2359").strip().strip('"').strip("'"),
        "imb_len": max(1, _as_int(inputs.get("imb_len"), 10)),
        "trend_length": max(1, _as_int(inputs.get("trend_length"), 50)),
        "rsi_length": max(1, _as_int(inputs.get("rsi_length"), 14)),
        "atr_len": max(1, _as_int(inputs.get("atr_len"), 14)),
        "side": side,
        "allow_long": side in ("buy", "both"),
        "allow_short": False if is_hisse else side in ("sell", "both"),
    }


def alma_iu_display_label(pine_code: str, overrides: dict | None = None) -> str:
    p = alma_iu_params_from_script(pine_code, overrides)
    title = _parse_indicator_title(pine_code)
    side = {"buy": "AL", "sell": "SAT", "both": "AL veya SAT"}.get(p["side"], "AL veya SAT")
    return f"ALMA_IU {side} (RR {p['rr']:g}, ALMA {p['alma_len']}) — {title}"


def _parse_session(text: str) -> tuple[int, int] | None:
    m = re.match(r"^(\d{4})-(\d{4})$", str(text or "").strip())
    if not m:
        return None
    a = int(m.group(1)[:2]) * 60 + int(m.group(1)[2:])
    b = int(m.group(2)[:2]) * 60 + int(m.group(2)[2:])
    return a, b


def _session_mask(index: pd.DatetimeIndex, params: dict) -> np.ndarray:
    minutes = index.hour.to_numpy() * 60 + index.minute.to_numpy()
    ok = np.zeros(len(index), dtype=bool)
    for enabled_key, sess_key in (("use_s1", "s1"), ("use_s2", "s2"), ("use_s3", "s3")):
        if not params.get(enabled_key):
            continue
        bounds = _parse_session(str(params.get(sess_key) or ""))
        if not bounds:
            continue
        start_m, end_m = bounds
        if start_m <= end_m:
            ok |= (minutes >= start_m) & (minutes <= end_m)
        else:
            ok |= (minutes >= start_m) | (minutes <= end_m)
    if not (params.get("use_s1") or params.get("use_s2") or params.get("use_s3")):
        return np.ones(len(index), dtype=bool)
    return ok


def _percentile_nearest_rank(series: pd.Series, length: int, pct: float) -> pd.Series:
    length = max(1, int(length))
    q = float(pct) / 100.0

    def _rank(window: np.ndarray) -> float:
        vals = window[np.isfinite(window)]
        if vals.size == 0:
            return np.nan
        ordered = np.sort(vals)
        # Pine nearest-rank: index = ceil(pct/100 * n), 1-based.
        idx = int(np.ceil(q * len(ordered))) - 1
        idx = min(max(idx, 0), len(ordered) - 1)
        return float(ordered[idx])

    return series.rolling(length, min_periods=length).apply(_rank, raw=True)


def _swing_extreme(
    high: np.ndarray,
    low: np.ndarray,
    i: int,
    *,
    want_low: bool,
    left: int,
    right: int,
    lookback: int,
) -> float:
    """Match Pine swingHigh/swingLow helpers at bar i (current)."""
    px = np.nan
    start = right + 1
    end = min(lookback, i)
    for age in range(start, end + 1):
        mid = i - age
        if mid - left < 0 or mid + right > i:
            continue
        if want_low:
            center = low[mid]
            if not np.isfinite(center):
                continue
            ok = True
            for l in range(1, left + 1):
                if low[mid + l] <= center:
                    ok = False
                    break
            if not ok:
                continue
            for r in range(1, right + 1):
                if low[mid - r] <= center:
                    ok = False
                    break
            if ok and (not np.isfinite(px) or center < px):
                px = float(center)
        else:
            center = high[mid]
            if not np.isfinite(center):
                continue
            ok = True
            for l in range(1, left + 1):
                if high[mid + l] >= center:
                    ok = False
                    break
            if not ok:
                continue
            for r in range(1, right + 1):
                if high[mid - r] >= center:
                    ok = False
                    break
            if ok and (not np.isfinite(px) or center > px):
                px = float(center)
    return float(px) if np.isfinite(px) else np.nan


def alma_iu_series(df: pd.DataFrame, **params) -> dict[str, Any]:
    """Full signal + trade simulation for ALMA_IU."""
    work = df.copy()
    if "Close" not in work.columns:
        raise ValueError("OHLCV Close gerekli")
    close = work["Close"].astype(float)
    high = work["High"].astype(float) if "High" in work.columns else close
    low = work["Low"].astype(float) if "Low" in work.columns else close
    idx = work.index
    n = len(work)
    if n == 0:
        return {
            "buy_sig": pd.Series(dtype=bool),
            "sell_sig": pd.Series(dtype=bool),
            "long_go": pd.Series(dtype=bool),
            "short_go": pd.Series(dtype=bool),
            "trades": [],
        }

    p = {
        "rr": 1.0,
        "max_away_pips": 0.0,
        "swing_left": 2,
        "swing_right": 2,
        "swing_lookback": 20,
        "sl_buf_pips": 0.0,
        "max_stop_pips": 0.0,
        "sl_mode": "Touch",
        "tp_mode": "Touch",
        "beyond_pts": 0.0,
        "raise_stop": False,
        "rr_trigger": 1.0,
        "rr_lock": 0.5,
        "trail_after": False,
        "rr_trail": 0.2,
        "flatten": False,
        "reverse_opp": False,
        "alma_len": 24,
        "alma_offset": 0.7,
        "alma_sigma": 4.0,
        "per_len": 21,
        "med_len": 21,
        "med_mult": 1.8,
        "use_s1": True,
        "use_s2": True,
        "use_s3": False,
        "s1": "0000-0800",
        "s2": "0800-1700",
        "s3": "1700-2359",
        "imb_len": 10,
        "trend_length": 50,
        "rsi_length": 14,
        "atr_len": 14,
        "allow_long": True,
        "allow_short": True,
        **params,
    }

    alma_s = alma(close, int(p["alma_len"]), float(p["alma_offset"]), float(p["alma_sigma"]))
    p75 = _percentile_nearest_rank(alma_s, int(p["per_len"]), 75)
    p25 = _percentile_nearest_rank(alma_s, int(p["per_len"]), 25)
    med = close.rolling(int(p["med_len"]), min_periods=int(p["med_len"])).median()
    med_abs = (close - med).abs()
    filt = med_abs.rolling(int(p["med_len"]), min_periods=int(p["med_len"])).median()
    long_c = close > (p75 + filt * float(p["med_mult"]))
    short_c = close < (p25 - filt)

    imb = int(p["imb_len"])
    bull_imb = close.rolling(imb).max() - close.shift(imb)
    bear_imb = close.shift(imb) - close.rolling(imb).min()
    atr_s = atr(high, low, close, int(p["atr_len"]))
    order_flow = bull_imb - bear_imb
    sma = close.rolling(int(p["trend_length"]), min_periods=int(p["trend_length"])).mean()
    bull_trend = sma + atr_s
    bear_trend = sma - atr_s
    trend_up = close > bull_trend
    trend_down = close < bear_trend
    rsi_s = rsi(close, int(p["rsi_length"]))

    c = close.to_numpy(dtype=float)
    h = high.to_numpy(dtype=float)
    l = low.to_numpy(dtype=float)
    of = order_flow.to_numpy(dtype=float)
    tu = trend_up.fillna(False).to_numpy(dtype=bool)
    td = trend_down.fillna(False).to_numpy(dtype=bool)
    rsi_a = rsi_s.to_numpy(dtype=float)
    lc = long_c.fillna(False).to_numpy(dtype=bool)
    sc = short_c.fillna(False).to_numpy(dtype=bool)
    p25_a = p25.to_numpy(dtype=float)
    p75_a = p75.to_numpy(dtype=float)
    atr_a = atr_s.to_numpy(dtype=float)
    session_ok = _session_mask(pd.DatetimeIndex(idx), p)

    qb = 0
    in_long = False
    in_short = False
    pending_buy = False
    pending_sell = False
    buy_sig = np.zeros(n, dtype=bool)
    sell_sig = np.zeros(n, dtype=bool)

    max_away = float(p["max_away_pips"]) * _PIP
    for i in range(n):
        if lc[i] and not sc[i]:
            qb = 1
        if sc[i]:
            qb = -1

        long_entry = False
        short_entry = False
        if (
            np.isfinite(of[i])
            and of[i] > 0
            and tu[i]
            and np.isfinite(rsi_a[i])
            and rsi_a[i] > 50
            and not in_long
        ):
            long_entry = True
            in_long = True
            in_short = False
        if (
            np.isfinite(of[i])
            and of[i] < 0
            and td[i]
            and np.isfinite(rsi_a[i])
            and rsi_a[i] < 50
            and not in_short
        ):
            short_entry = True
            in_short = True
            in_long = False

        bsig = (long_entry and qb == 1) or (pending_buy and qb == 1 and in_long)
        ssig = (short_entry and qb == -1) or (pending_sell and qb == -1 and in_short)
        if max_away > 0:
            if bsig and np.isfinite(p25_a[i]) and abs(c[i] - p25_a[i]) > max_away:
                bsig = False
            if ssig and np.isfinite(p75_a[i]) and abs(c[i] - p75_a[i]) > max_away:
                ssig = False
        buy_sig[i] = bool(bsig)
        sell_sig[i] = bool(ssig)
        pending_buy = bool(long_entry and qb != 1)
        pending_sell = bool(short_entry and qb != -1)

    # Trade simulation
    sl_buffer = (float(p["sl_buf_pips"]) if float(p["sl_buf_pips"]) > 0 else 10.0) * _PIP
    max_stop = float(p["max_stop_pips"]) * _PIP
    beyond = float(p["beyond_pts"]) * _PIP
    rr = float(p["rr"])
    reverse_opp = bool(p["reverse_opp"])
    flatten = bool(p["flatten"])
    sl_mode = str(p["sl_mode"])
    tp_mode = str(p["tp_mode"])
    raise_stop = bool(p["raise_stop"])
    trail_after = bool(p["trail_after"])
    rr_trigger = float(p["rr_trigger"])
    rr_lock = float(p["rr_lock"])
    rr_trail = float(p["rr_trail"])
    swing_left = int(p["swing_left"])
    swing_right = int(p["swing_right"])
    swing_lookback = int(p["swing_lookback"])
    allow_long = bool(p["allow_long"])
    allow_short = bool(p["allow_short"])

    pos = 0
    locked_sl = np.nan
    locked_tp = np.nan
    fill_sl = np.nan
    fill_tp = np.nan
    orig_risk = np.nan
    locked_entry = np.nan
    stop_raised = False
    entry_i = -1
    trades: list[dict] = []
    long_go = np.zeros(n, dtype=bool)
    short_go = np.zeros(n, dtype=bool)

    def _close_trade(i: int, price: float, reason: str) -> None:
        nonlocal pos, locked_sl, locked_tp, fill_sl, fill_tp, orig_risk, locked_entry, stop_raised, entry_i
        if pos == 0 or entry_i < 0 or not np.isfinite(locked_entry):
            pos = 0
            return
        if pos > 0:
            pnl = (price / locked_entry - 1.0) * 100.0
            side = "long"
        else:
            pnl = (locked_entry / price - 1.0) * 100.0 if price else 0.0
            side = "short"
        trades.append(
            {
                "side": side,
                "entry_i": entry_i,
                "exit_i": i,
                "entry_time": str(idx[entry_i]),
                "exit_time": str(idx[i]),
                "entry": float(locked_entry),
                "exit": float(price),
                "stop": float(locked_sl) if np.isfinite(locked_sl) else None,
                "target": float(locked_tp) if np.isfinite(locked_tp) else None,
                "pnl_pct": float(pnl),
                "reason": reason,
            }
        )
        pos = 0
        locked_sl = locked_tp = fill_sl = fill_tp = orig_risk = locked_entry = np.nan
        stop_raised = False
        entry_i = -1

    for i in range(n):
        flat = pos == 0
        long_now = pos > 0
        short_now = pos < 0
        bsig = bool(buy_sig[i] and session_ok[i])
        ssig = bool(sell_sig[i] and session_ok[i])
        rev_to_long = reverse_opp and short_now and bsig
        rev_to_short = reverse_opp and long_now and ssig
        enter_long = (
            not flatten
            and allow_long
            and bsig
            and (flat or rev_to_long)
        )
        enter_short = (
            not flatten
            and allow_short
            and ssig
            and (flat or rev_to_short)
        )

        if flat:
            locked_sl = locked_tp = fill_sl = fill_tp = orig_risk = locked_entry = np.nan
            stop_raised = False

        if flatten and not flat:
            _close_trade(i, float(c[i]), "flatten")
            continue

        # Manage open trade exits / raise before new entries (except reverse entries).
        if not flatten and not enter_long and not enter_short and pos != 0 and np.isfinite(locked_sl):
            if raise_stop and np.isfinite(orig_risk) and orig_risk > 0 and np.isfinite(locked_entry):
                if pos > 0:
                    probe = float(c[i]) if sl_mode == "Bar close" else float(h[i])
                    progress = (probe - locked_entry) / orig_risk
                    if (not stop_raised) and progress >= rr_trigger:
                        lock_px = locked_entry + rr_lock * orig_risk
                        if lock_px < c[i] and lock_px > locked_sl:
                            locked_sl = lock_px
                            fill_sl = (
                                np.nan
                                if sl_mode == "Bar close"
                                else (lock_px - beyond if sl_mode == "Beyond" else lock_px)
                            )
                            stop_raised = True
                    if trail_after and stop_raised and rr_trail > 0:
                        extra = int(np.floor((progress - rr_trigger) / rr_trail + 1e-8))
                        if extra > 0:
                            trail_px = locked_entry + (rr_lock + extra * rr_trail) * orig_risk
                            if trail_px < c[i] and trail_px > locked_sl:
                                locked_sl = trail_px
                                fill_sl = (
                                    np.nan
                                    if sl_mode == "Bar close"
                                    else (trail_px - beyond if sl_mode == "Beyond" else trail_px)
                                )
                elif pos < 0:
                    probe = float(c[i]) if sl_mode == "Bar close" else float(l[i])
                    progress = (locked_entry - probe) / orig_risk
                    if (not stop_raised) and progress >= rr_trigger:
                        lock_px = locked_entry - rr_lock * orig_risk
                        if lock_px > c[i] and lock_px < locked_sl:
                            locked_sl = lock_px
                            fill_sl = (
                                np.nan
                                if sl_mode == "Bar close"
                                else (lock_px + beyond if sl_mode == "Beyond" else lock_px)
                            )
                            stop_raised = True
                    if trail_after and stop_raised and rr_trail > 0:
                        extra = int(np.floor((progress - rr_trigger) / rr_trail + 1e-8))
                        if extra > 0:
                            trail_px = locked_entry - (rr_lock + extra * rr_trail) * orig_risk
                            if trail_px > c[i] and trail_px < locked_sl:
                                locked_sl = trail_px
                                fill_sl = (
                                    np.nan
                                    if sl_mode == "Bar close"
                                    else (trail_px + beyond if sl_mode == "Beyond" else trail_px)
                                )

            closed = False
            if pos > 0:
                if sl_mode == "Bar close" and c[i] <= locked_sl:
                    _close_trade(i, float(c[i]), "stop")
                    closed = True
                elif tp_mode == "Bar close" and np.isfinite(locked_tp) and c[i] >= locked_tp:
                    _close_trade(i, float(c[i]), "target")
                    closed = True
                elif sl_mode != "Bar close" and np.isfinite(fill_sl) and l[i] <= fill_sl:
                    _close_trade(i, float(fill_sl), "stop")
                    closed = True
                elif tp_mode != "Bar close" and np.isfinite(fill_tp) and h[i] >= fill_tp:
                    _close_trade(i, float(fill_tp), "target")
                    closed = True
            elif pos < 0:
                if sl_mode == "Bar close" and c[i] >= locked_sl:
                    _close_trade(i, float(c[i]), "stop")
                    closed = True
                elif tp_mode == "Bar close" and np.isfinite(locked_tp) and c[i] <= locked_tp:
                    _close_trade(i, float(c[i]), "target")
                    closed = True
                elif sl_mode != "Bar close" and np.isfinite(fill_sl) and h[i] >= fill_sl:
                    _close_trade(i, float(fill_sl), "stop")
                    closed = True
                elif tp_mode != "Bar close" and np.isfinite(fill_tp) and l[i] <= fill_tp:
                    _close_trade(i, float(fill_tp), "target")
                    closed = True
            if closed:
                # After close, still allow same-bar reverse entry below.
                flat = True
                long_now = short_now = False

        if enter_long:
            if rev_to_long and pos < 0:
                _close_trade(i, float(c[i]), "reverse")
            pad = max(float(atr_a[i]) if np.isfinite(atr_a[i]) else 0.0, 10 * _PIP)
            swing = _swing_extreme(
                h, l, i, want_low=True, left=swing_left, right=swing_right, lookback=swing_lookback
            )
            sl = (c[i] - pad) if not np.isfinite(swing) else (swing - sl_buffer)
            dist = c[i] - sl
            if dist <= 0:
                sl = c[i] - pad
                dist = pad
            if max_stop > 0:
                sl = max(sl, c[i] - max_stop)
                dist = c[i] - sl
            locked_sl = sl
            locked_tp = c[i] + rr * dist
            orig_risk = dist
            locked_entry = float(c[i])
            stop_raised = False
            fill_sl = np.nan if sl_mode == "Bar close" else (sl - beyond if sl_mode == "Beyond" else sl)
            fill_tp = (
                np.nan
                if tp_mode == "Bar close"
                else (locked_tp + beyond if tp_mode == "Beyond" else locked_tp)
            )
            pos = 1
            entry_i = i
            long_go[i] = True
        elif enter_short:
            if rev_to_short and pos > 0:
                _close_trade(i, float(c[i]), "reverse")
            pad = max(float(atr_a[i]) if np.isfinite(atr_a[i]) else 0.0, 10 * _PIP)
            swing = _swing_extreme(
                h, l, i, want_low=False, left=swing_left, right=swing_right, lookback=swing_lookback
            )
            sl = (c[i] + pad) if not np.isfinite(swing) else (swing + sl_buffer)
            dist = sl - c[i]
            if dist <= 0:
                sl = c[i] + pad
                dist = pad
            if max_stop > 0:
                sl = min(sl, c[i] + max_stop)
                dist = sl - c[i]
            locked_sl = sl
            locked_tp = c[i] - rr * dist
            orig_risk = dist
            locked_entry = float(c[i])
            stop_raised = False
            fill_sl = np.nan if sl_mode == "Bar close" else (sl + beyond if sl_mode == "Beyond" else sl)
            fill_tp = (
                np.nan
                if tp_mode == "Bar close"
                else (locked_tp - beyond if tp_mode == "Beyond" else locked_tp)
            )
            pos = -1
            entry_i = i
            short_go[i] = True

    if pos != 0 and n:
        _close_trade(n - 1, float(c[n - 1]), "end")

    return {
        "buy_sig": pd.Series(buy_sig, index=idx),
        "sell_sig": pd.Series(sell_sig, index=idx),
        "long_go": pd.Series(long_go, index=idx),
        "short_go": pd.Series(short_go, index=idx),
        "p75": p75,
        "p25": p25,
        "qb": None,
        "trades": trades,
    }


def alma_iu_snapshot(df: pd.DataFrame, **params) -> dict:
    """Last closed-bar AL / SAT for scanners."""
    out = {
        "pine_al": False,
        "alma_iu_buy": False,
        "alma_iu_sell": False,
        "alma_iu_side": str(params.get("side") or "both"),
        "alma_iu_bar_shift": 0,
        "buy": False,
        "sell": False,
    }
    if df is None or len(df) < 60:
        return out
    series = alma_iu_series(df, **params)
    buy_s = series["buy_sig"]
    sell_s = series["sell_sig"]
    # Prefer signal on the last fully available bar (index -1 after unclosed drop).
    for shift in (0, 1):
        if len(df) <= shift:
            break
        at = -1 - shift
        buy = bool(buy_s.iloc[at]) and bool(params.get("allow_long", True))
        sell = bool(sell_s.iloc[at]) and bool(params.get("allow_short", True))
        # Session already baked into buy_sig for entries; for scan use raw IU+QB
        # agreement on that bar — buy_sig already includes session in series for go,
        # but buy_sig itself is pre-session. Apply session here.
        sess = _session_mask(pd.DatetimeIndex(df.index), {**params})
        if not sess[at]:
            buy = sell = False
        if buy or sell:
            out.update(
                {
                    "pine_al": True,
                    "alma_iu_buy": buy,
                    "alma_iu_sell": sell,
                    "alma_iu_bar_shift": shift,
                    "buy": buy,
                    "sell": sell,
                }
            )
            break
    return out


def alma_iu_from_script(
    df: pd.DataFrame, pine_code: str, pine_input_overrides: dict | None = None
) -> bool:
    params = alma_iu_params_from_script(pine_code, pine_input_overrides)
    return bool(alma_iu_snapshot(df, **params).get("pine_al"))


_ALMA_IU_XAU_NAME = "ALMA_IU 3.22 XAU"
_ALMA_IU_HISSE_NAME = "ALMA_IU 3.21.1 Hisse"


def _ensure_alma_iu_named_script(path_name: str, display_name: str) -> None:
    """Upsert one ALMA_IU example by exact display name (never steals another variant)."""
    from pathlib import Path

    from app.config import BASE_DIR
    from app.database import PineScript, SessionLocal
    from app.services.pine_storage import save_pine_script

    path = BASE_DIR / "examples" / path_name
    if not path.is_file():
        return
    content = path.read_text(encoding="utf-8")
    if not is_alma_iu_script(content):
        return
    label = alma_iu_display_label(content)
    db = SessionLocal()
    try:
        row = (
            db.query(PineScript)
            .filter(PineScript.name == display_name)
            .order_by(PineScript.id.asc())
            .first()
        )
        if row is None and display_name == _ALMA_IU_XAU_NAME:
            # Migrate an older unnamed / generic ALMA_IU upload onto the XAU slot only.
            reserved = {_ALMA_IU_XAU_NAME, _ALMA_IU_HISSE_NAME}
            for cand in db.query(PineScript).order_by(PineScript.id.asc()).all():
                if (cand.name or "") in reserved:
                    continue
                if is_alma_iu_script(cand.pine_content or ""):
                    row = cand
                    break
        if row is None:
            save_pine_script(
                db,
                content=content,
                display_name=display_name,
                original_filename=path.name,
                al_condition=label,
                al_source=ALMA_IU_SOURCE,
            )
            return
        changed = (
            (row.pine_content or "") != content
            or row.al_source != ALMA_IU_SOURCE
            or (row.name or "") != display_name
        )
        if not changed:
            return
        row.pine_content = content
        row.al_condition = label
        row.al_source = ALMA_IU_SOURCE
        row.filename = path.name
        row.name = display_name
        if row.file_path:
            dest = Path(row.file_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
        db.commit()
    finally:
        db.close()


def ensure_alma_iu_script() -> None:
    """Keep the ALMA_IU XAU example available in the Pine list and tester strategies."""
    _ensure_alma_iu_named_script("alma_iu_322.pine", _ALMA_IU_XAU_NAME)


def ensure_alma_iu_hisse_script() -> None:
    """Keep the ALMA_IU Hisse (long-only BIST cash) example in tester strategies."""
    _ensure_alma_iu_named_script("alma_iu_3211_hisse.pine", _ALMA_IU_HISSE_NAME)
