"""Tester/backtest path for uploaded Pine engines (currently ALMA_IU)."""

from __future__ import annotations

import itertools
import logging
import time
from typing import Any, Callable

from app.database import SessionLocal, PineScript
from app.services.bias_optimizer import (
    BACKTEST_PERIODS,
    TESTER_TIMEFRAMES,
    OptimizeCancelled,
    ProgressCallback,
    SnapshotCallback,
    StopCheck,
    _assemble_found,
    _bar_step_minutes,
    _progress_step,
    _public_params,
    _sanitize_metrics,
    _search_progress_label,
    _values_from_spec,
    build_strategy_chart,
    format_eta,
    load_backtest_frame,
    prepare_backtest_ohlcv,
)
from app.services.borsapy_client import coverage_note, coverage_ok, scan_range_text
from app.services.pine_alma_iu import (
    ALMA_IU_SOURCE,
    alma_iu_params_from_script,
    alma_iu_series,
    is_alma_iu_script,
)
from app.services.pine_market_bias import summarize_bias_trades
from app.services.pine_parser import extract_al_condition
from app.services.pine_storage import load_pine_content
from app.utils.json_safe import json_safe

logger = logging.getLogger(__name__)

BACKTESTABLE_SOURCES = frozenset({ALMA_IU_SOURCE, "market_bias"})


def list_tester_strategies() -> list[dict[str, Any]]:
    """Built-in Bias + uploaded scripts that can run a trade backtest."""
    rows: list[dict[str, Any]] = [
        {
            "key": "bias",
            "pine_script_id": None,
            "name": "Market Bias (built-in)",
            "al_source": "market_bias",
            "backtest": True,
        }
    ]
    db = SessionLocal()
    try:
        for row in db.query(PineScript).order_by(PineScript.name.asc()).all():
            source = (row.al_source or "").strip()
            if not source:
                sig = extract_al_condition(row.pine_content or "")
                source = (sig.source if sig else "") or ""
                if source and source != row.al_source:
                    row.al_source = source
                    db.commit()
            if source not in BACKTESTABLE_SOURCES:
                continue
            rows.append(
                {
                    "key": f"pine:{row.id}",
                    "pine_script_id": int(row.id),
                    "name": row.name or f"Script #{row.id}",
                    "al_source": source,
                    "backtest": True,
                }
            )
    finally:
        db.close()
    return rows


def _load_pine(pine_script_id: int) -> tuple[str, str, str]:
    db = SessionLocal()
    try:
        row = db.query(PineScript).filter(PineScript.id == int(pine_script_id)).first()
        if not row:
            raise ValueError("Pine script bulunamadı")
        code = load_pine_content(row)
        sig = extract_al_condition(code)
        source = (row.al_source or (sig.source if sig else "") or "").strip()
        if source and source != (row.al_source or ""):
            row.al_source = source
            if sig and sig.condition:
                row.al_condition = sig.condition
            db.commit()
        name = row.name or f"Script #{pine_script_id}"
        return code, source, name
    finally:
        db.close()


def _alma_grid_legacy(body: dict[str, Any], base: dict[str, Any]) -> dict[str, list]:
    """Fallback when UI still sends Bias-shaped axes."""
    flags = body.get("optimize") if isinstance(body.get("optimize"), dict) else {}

    def on(key: str, default: bool = True) -> bool:
        if key not in flags:
            return default
        return bool(flags.get(key))

    alma_vals = _values_from_spec(body.get("ha_len"), integer=True, fallback=[base["alma_len"]])
    med_vals = _values_from_spec(body.get("ha_len2"), integer=True, fallback=[base["med_len"]])
    per_vals = _values_from_spec(body.get("osc_len"), integer=True, fallback=[base["per_len"]])
    rr_vals = _values_from_spec(body.get("rr_mult"), integer=False, fallback=[base["rr"]])
    swing_vals = _values_from_spec(body.get("swing_bars"), integer=True, fallback=[base["swing_left"]])
    rev_raw = body.get("reverse_exit")
    if isinstance(rev_raw, str) and "," in rev_raw:
        rev_vals = [x.strip().lower() in ("true", "1", "yes") for x in rev_raw.split(",") if x.strip()]
    elif rev_raw is None:
        rev_vals = [bool(base["reverse_opp"])]
    else:
        rev_vals = [str(rev_raw).strip().lower() in ("true", "1", "yes", "on")]

    return {
        "alma_len": alma_vals if on("ha_len") else [alma_vals[0]],
        "med_len": med_vals if on("ha_len2") else [med_vals[0]],
        "per_len": per_vals if on("osc_len") else [per_vals[0]],
        "rr": rr_vals if on("rr_mult") else [rr_vals[0]],
        "swing_left": swing_vals if on("swing_bars") else [swing_vals[0]],
        "reverse_opp": rev_vals if on("reverse_exit") else [rev_vals[0]],
        "med_mult": [base["med_mult"]],
    }


def _expand_grid(grid: dict[str, list], max_combos: int) -> list[dict[str, Any]]:
    keys = list(grid.keys())
    values = [list(grid[k]) or [None] for k in keys]
    combos = []
    for row in itertools.product(*values):
        combos.append(dict(zip(keys, row)))
        if len(combos) >= max_combos:
            break
    return combos


def _hhmm(minutes: int) -> str:
    m = int(minutes) % (24 * 60)
    return f"{m // 60:02d}{m % 60:02d}"


def _session_values(spec: dict[str, Any]) -> list[str]:
    """Expand session start/end minute ranges into TradingView `HHMM-HHMM` strings."""
    from app.services.bias_optimizer import numeric_span

    def _mins(raw: Any, fallback: int) -> int:
        try:
            return int(float(raw))
        except (TypeError, ValueError):
            return fallback

    enabled = bool(spec.get("enabled"))
    start0 = _mins(spec.get("start_from", spec.get("start")), 0)
    end0 = _mins(spec.get("end_from", spec.get("end")), start0 + 60)
    if not enabled:
        return [f"{_hhmm(start0)}-{_hhmm(end0)}"]

    start_step = max(1, _mins(spec.get("start_step", 30), 30))
    end_step = max(1, _mins(spec.get("end_step", 30), 30))
    start_to = _mins(spec.get("start_to", start0), start0)
    end_to = _mins(spec.get("end_to", end0), end0)
    starts = [int(v) for v in numeric_span(start0, start_to, start_step, integer=True)] or [start0]
    ends = [int(v) for v in numeric_span(end0, end_to, end_step, integer=True)] or [end0]
    out: list[str] = []
    seen: set[str] = set()
    for s in starts:
        for e in ends:
            # Allow overnight windows (e.g. 2200-0200); skip empty same-minute windows.
            if s == e:
                continue
            text = f"{_hhmm(s)}-{_hhmm(e)}"
            if text not in seen:
                seen.add(text)
                out.append(text)
    return out or [f"{_hhmm(start0)}-{_hhmm(end0)}"]


def _pine_override_combos(body: dict[str, Any], max_combos: int) -> list[dict[str, Any]] | None:
    """Build Pine input override combos from tester `pine_param_grid`.

    Empty dict means “Pine mode, use script defaults only” (single combo),
    not “fall back to Bias-shaped legacy axes”.
    """
    from app.services.bias_optimizer import numeric_span

    if "pine_param_grid" not in body:
        return None
    raw = body.get("pine_param_grid")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return None
    if not raw:
        return [{}]
    axes: dict[str, list[Any]] = {}
    for name, spec in raw.items():
        if not isinstance(spec, dict):
            continue
        key = str(name)
        typ = str(spec.get("type") or "float").lower()
        enabled = bool(spec.get("enabled"))
        if typ == "session":
            axes[key] = _session_values(spec)
        elif typ in ("int", "float"):
            start = spec.get("start", spec.get("value"))
            stop = spec.get("stop", start)
            step = spec.get("step", 1 if typ == "int" else 0.1)
            if start is None:
                continue
            if enabled:
                vals = numeric_span(start, stop, step, integer=(typ == "int"))
            else:
                cast = int if typ == "int" else float
                try:
                    vals = [cast(start)]
                except (TypeError, ValueError):
                    continue
            axes[key] = vals or [start]
        elif typ == "bool":
            mode = str(spec.get("mode") or "value").lower()
            if enabled and mode in ("both", "true,false", "true, false"):
                axes[key] = [True, False]
            else:
                axes[key] = [bool(spec.get("value"))]
        else:
            if enabled and isinstance(spec.get("values"), list) and spec["values"]:
                axes[key] = list(spec["values"])
            else:
                axes[key] = [spec.get("value")]
    if not axes:
        return None
    return _expand_grid(axes, max_combos)


def _row_from_alma(
    params: dict[str, Any],
    metrics: dict[str, Any],
    *,
    pine_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    swing = int(params.get("swing_left") or 2)
    public = {
        "ha_len": int(params.get("alma_len") or 0),
        "ha_len2": int(params.get("med_len") or 0),
        "osc_len": int(params.get("per_len") or 0),
        "ha_htf": "",
        "exitMode": str(params.get("sl_mode") or "Touch"),
        "rrMult": float(params.get("rr") or 0),
        "swingBars": swing,
        "tp_pct": 0.0,
        "sl_pct": 0.0,
        "maxSame": 1,
        "reverse_exit": bool(params.get("reverse_opp")),
        "require_bar": False,
        "alma_len": int(params.get("alma_len") or 0),
        "med_len": int(params.get("med_len") or 0),
        "per_len": int(params.get("per_len") or 0),
        "med_mult": float(params.get("med_mult") or 0),
        "strategy": ALMA_IU_SOURCE,
    }
    if pine_overrides:
        public["pine_overrides"] = pine_overrides
        public["strategy"] = ALMA_IU_SOURCE
    return {
        **metrics,
        "params": public,
    }


def run_alma_iu_optimize(
    body: dict[str, Any],
    *,
    pine_code: str,
    script_name: str,
    on_progress: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
    on_partial: SnapshotCallback | None = None,
    on_frame: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    from app.services.bias_optimizer import resolve_tester_market
    from app.services.fx_data import FX_BACKTEST_EXCHANGE, is_fx_pair
    from app.services.ticker_format import clean_fx_symbol, clean_us_symbol
    from app.services.borsapy_client import backtest_period_days

    raw_symbol = str(body.get("symbol") or "").strip().upper()
    market = resolve_tester_market(raw_symbol, body.get("market"))
    fx_mode = market == "fx" or is_fx_pair(raw_symbol)
    if fx_mode:
        symbol = clean_fx_symbol(raw_symbol)
        market = "fx"
    elif market == "nasdaq":
        symbol = clean_us_symbol(raw_symbol)
    else:
        symbol = raw_symbol
    timeframe = str(body.get("timeframe") or "15m").strip()
    period = str(body.get("period") or "60d").strip() or "60d"
    if period not in BACKTEST_PERIODS:
        raise ValueError("Veri süresi 40 gün–2 yıl aralığında olmalı")
    if not symbol:
        raise ValueError("Sembol gerekli")
    if timeframe not in TESTER_TIMEFRAMES:
        raise ValueError("Periyot 3m, 5m, 7m, 10m, 15m, 30m, 1h veya 1d olmalı")

    def stopped() -> bool:
        return bool(should_stop and should_stop())

    if stopped():
        raise OptimizeCancelled("Tarama durduruldu")

    side = str(body.get("side") or "both").strip().lower()
    overrides = {"scan_side": side}
    if isinstance(body.get("pine_input_overrides"), dict):
        overrides.update(body["pine_input_overrides"])
    base = alma_iu_params_from_script(pine_code, overrides)
    max_combos = max(1, min(50000, int(body.get("max_combos") or 500)))
    pine_combos = _pine_override_combos(body, max_combos)
    use_pine_grid = pine_combos is not None
    if use_pine_grid:
        combos = pine_combos
        space = len(combos)
    else:
        grid = _alma_grid_legacy(body, base)
        combos = _expand_grid(grid, max_combos)
        space = 1
        for vals in grid.values():
            space *= max(1, len(vals))

    if fx_mode:
        feed_label = f"{FX_BACKTEST_EXCHANGE}:{symbol}"
    elif market == "nasdaq":
        from app.services.ticker_format import us_tv_exchange

        feed_label = f"{us_tv_exchange(raw_symbol, 'nasdaq')}:{symbol}"
    else:
        feed_label = symbol
    if on_progress:
        on_progress("downloading", 0, 1, f"{feed_label} {timeframe} indiriliyor")
    df = load_backtest_frame(symbol, timeframe, period, market=market)
    if on_frame:
        on_frame(df)
    if stopped():
        raise OptimizeCancelled("Tarama durduruldu")

    filters = {
        "min_win_rate": float(body.get("min_win_rate") or 0),
        "max_drawdown": float(body.get("max_drawdown") if body.get("max_drawdown") is not None else 100),
        "min_profit_factor": float(body.get("min_profit_factor") or 0),
        "min_profit": float(body.get("min_profit") or 0),
        "min_trades": float(body.get("min_trades") or 8),
    }
    start = df.index[0]
    end = df.index[-1]
    try:
        span_days = int((end - start).days)
    except Exception:
        span_days = 0

    meta = {
        "symbol": symbol,
        "market": market,
        "tv_symbol": feed_label,
        "timeframe": timeframe,
        "period": period,
        "bars": int(len(df)),
        "from": start.isoformat() if hasattr(start, "isoformat") else str(start),
        "to": end.isoformat() if hasattr(end, "isoformat") else str(end),
        "filters": filters,
        "grid_size": space,
        "sampling": "alma_iu",
        "scan_range": scan_range_text(start, end),
        "bar_step_min": _bar_step_minutes(df),
        "requested_days": backtest_period_days(period),
        "actual_days": span_days,
        "coverage_ok": coverage_ok(period, span_days),
        "coverage_note": coverage_note(timeframe, period, span_days, start=start, end=end),
        "strategy": ALMA_IU_SOURCE,
        "strategy_name": script_name,
        "pine_script_id": body.get("pine_script_id"),
    }

    frame = prepare_backtest_ohlcv(df)
    tested = passed = errors = 0
    first_error = ""
    rows: list[dict[str, Any]] = []
    refs: list[dict[str, Any]] = []
    scan_all = bool(body.get("scan_all"))

    ref_raw = body.get("reference") if isinstance(body.get("reference"), dict) else {}
    ref_override = None
    if ref_raw.get("enabled", True):
        if use_pine_grid and isinstance(ref_raw.get("pine_overrides"), dict):
            ref_override = dict(ref_raw["pine_overrides"])
        else:
            swing = int(ref_raw.get("swing_bars") or base["swing_left"])
            ref_override = {
                "alma_len": int(ref_raw.get("ha_len") or base["alma_len"]),
                "med_len": int(ref_raw.get("ha_len2") or base["med_len"]),
                "per_len": int(ref_raw.get("osc_len") or base["per_len"]),
                "rr": float(ref_raw.get("rr_mult") or base["rr"]),
                "swing_left": swing,
                "swing_right": swing,
                "reverse_opp": str(ref_raw.get("reverse_exit", base["reverse_opp"])).lower()
                in ("true", "1", "yes", "on"),
                "med_mult": float(base["med_mult"]),
            }

    work_combos: list[tuple[dict[str, Any], bool]] = []
    if ref_override is not None:
        work_combos.append((ref_override, True))
    for combo in combos:
        work_combos.append((combo, False))
    total = max(1, len(work_combos))

    grid_raw = body.get("pine_param_grid") if isinstance(body.get("pine_param_grid"), dict) else {}
    scanned_axes = [
        str(name)
        for name, spec in grid_raw.items()
        if isinstance(spec, dict) and spec.get("enabled")
    ]
    if scanned_axes:
        axis_bit = f"{len(scanned_axes)} eksen: {', '.join(scanned_axes[:6])}"
        if len(scanned_axes) > 6:
            axis_bit += "…"
        mode_bit = f"ALMA_IU Pine ızgarası ({axis_bit})"
    elif use_pine_grid:
        mode_bit = "ALMA_IU Pine ızgarası (tek set / varsayılanlar)"
    else:
        mode_bit = "ALMA_IU tarama"
    meta["scan_axes"] = scanned_axes
    meta["scan_detail"] = mode_bit

    if on_progress:
        on_progress(
            "searching",
            0,
            total,
            f"{mode_bit} · {_search_progress_label(0, total, space, pct=0)}",
        )

    started_mono = time.monotonic()
    step = _progress_step(total)

    for i, (combo, is_ref) in enumerate(work_combos):
        if stopped():
            raise OptimizeCancelled("Tarama durduruldu")
        tested += 1
        try:
            if use_pine_grid:
                pine_over = {**overrides, **combo}
                params = alma_iu_params_from_script(pine_code, pine_over)
            else:
                pine_over = dict(combo)
                params = {
                    **base,
                    **combo,
                    "swing_right": int(combo.get("swing_left") or base["swing_right"]),
                    "allow_long": side in ("buy", "both"),
                    "allow_short": side in ("sell", "both"),
                }
            params["allow_long"] = side in ("buy", "both")
            params["allow_short"] = side in ("sell", "both")
            series = alma_iu_series(frame, **params)
            metrics = _sanitize_metrics(summarize_bias_trades(series.get("trades") or []))
            ok = (
                metrics["trades"] >= filters["min_trades"]
                and metrics["win_rate"] >= filters["min_win_rate"]
                and metrics["profit_factor"] >= filters["min_profit_factor"]
                and metrics["net_profit_pct"] >= filters["min_profit"]
                and metrics["max_drawdown"] <= filters["max_drawdown"]
            )
            row = _row_from_alma(params, metrics, pine_overrides=pine_over if use_pine_grid else None)
            row["passed"] = bool(ok)
            if is_ref:
                row["tag"] = "referans"
                refs.append(row)
            elif ok or scan_all:
                if ok:
                    passed += 1
                rows.append(row)
        except Exception as exc:
            errors += 1
            if not first_error:
                first_error = str(exc)
            logger.warning("ALMA_IU combo failed: %s", exc)
        done = i + 1
        tick = done == total or done <= 3 or done % step == 0
        if on_progress and tick:
            elapsed = time.monotonic() - started_mono
            pct = 100.0 * done / total if total else 0.0
            eta = ""
            if done < total and done >= 2 and elapsed >= 1.0:
                eta = format_eta(elapsed * (total - done) / done)
            on_progress(
                "searching",
                done,
                total,
                f"{mode_bit} · {_search_progress_label(done, total, space, pct=pct, eta=eta)}",
            )
        if on_partial and (tick or done == total):
            found = _assemble_found(
                tested=tested,
                passed=passed,
                errors=errors,
                first_error=first_error,
                cancelled=False,
                partial=True,
                refs=refs,
                rows=rows,
            )
            on_partial({**meta, "combo_count": tested, **found})

    rows.sort(key=lambda r: (-float(r.get("profit_factor") or 0), -float(r.get("win_rate") or 0)))
    found = _assemble_found(
        tested=tested,
        passed=passed,
        errors=errors,
        first_error=first_error,
        cancelled=False,
        partial=False,
        refs=refs,
        rows=rows,
    )
    return {**meta, "combo_count": tested, **found}


def chart_alma_iu_combo(
    df,
    *,
    chart_tf: str,
    pine_code: str,
    params: dict[str, Any],
    start_equity: float = 10000.0,
) -> dict[str, Any]:
    frame = prepare_backtest_ohlcv(df)
    if frame is None or frame.empty:
        raise RuntimeError("OHLCV hazırlanamadı")
    # Prefer full Pine overrides from a tester row; else Bias-shaped public params.
    pine_over = params.get("pine_overrides") if isinstance(params.get("pine_overrides"), dict) else None
    if pine_over:
        engine = alma_iu_params_from_script(pine_code, pine_over)
    else:
        mapped = {
            "alma_len": int(params.get("alma_len") or params.get("ha_len") or 24),
            "med_len": int(params.get("med_len") or params.get("ha_len2") or 21),
            "per_len": int(params.get("per_len") or params.get("osc_len") or 21),
            "rr": float(params.get("rr") or params.get("rrMult") or params.get("rr_mult") or 1.0),
            "swing_left": int(params.get("swing_left") or params.get("swingBars") or params.get("swing_bars") or 2),
            "reverse_opp": bool(
                params.get("reverse_opp")
                if "reverse_opp" in params
                else params.get("reverse_exit", False)
            ),
            "med_mult": float(params.get("med_mult") or 1.8),
        }
        mapped["swing_right"] = mapped["swing_left"]
        base = alma_iu_params_from_script(pine_code, mapped)
        engine = {**base, **mapped}
    series = alma_iu_series(frame, **engine)
    trades = list(series.get("trades") or [])
    metrics = _sanitize_metrics(summarize_bias_trades(trades, start_equity=start_equity))
    curve = build_strategy_chart(trades, start_equity=start_equity)
    start = frame.index[0]
    end = frame.index[-1]
    return json_safe(
        {
            "timeframe": chart_tf,
            "bars": int(len(frame)),
            "from": start.isoformat() if hasattr(start, "isoformat") else str(start),
            "to": end.isoformat() if hasattr(end, "isoformat") else str(end),
            "params": {
                **_public_params(
                    {
                        "ha_len": engine["alma_len"],
                        "ha_len2": engine["med_len"],
                        "osc_len": engine["per_len"],
                        "ha_htf": "",
                        "exit_mode": "Swing RR",
                        "rr_mult": engine["rr"],
                        "swing_bars": engine["swing_left"],
                        "tp_pct": 0.0,
                        "sl_pct": 0.0,
                        "max_same": 1,
                        "reverse_exit": engine["reverse_opp"],
                        "require_bar": False,
                    }
                ),
                "alma_len": engine["alma_len"],
                "med_len": engine["med_len"],
                "per_len": engine["per_len"],
                "med_mult": engine["med_mult"],
                "strategy": ALMA_IU_SOURCE,
            },
            "metrics": metrics,
            "trades": trades,
            **curve,
        }
    )


def run_selected_optimize(
    body: dict[str, Any],
    on_progress: ProgressCallback | None = None,
    should_stop: StopCheck | None = None,
    on_partial: SnapshotCallback | None = None,
    on_frame: Callable[[Any], None] | None = None,
) -> dict[str, Any]:
    """Dispatch Bias vs uploaded backtestable script."""
    from app.services.bias_optimizer import run_bias_optimize

    pine_id = body.get("pine_script_id")
    strategy = str(body.get("strategy") or "").strip().lower()
    if not pine_id and strategy in ("", "bias", "market_bias"):
        return run_bias_optimize(
            body,
            on_progress=on_progress,
            should_stop=should_stop,
            on_partial=on_partial,
            on_frame=on_frame,
        )
    if not pine_id:
        raise ValueError("Pine script seçilmedi")
    code, source, name = _load_pine(int(pine_id))
    if source == ALMA_IU_SOURCE or is_alma_iu_script(code):
        return run_alma_iu_optimize(
            {**body, "pine_script_id": int(pine_id)},
            pine_code=code,
            script_name=name,
            on_progress=on_progress,
            should_stop=should_stop,
            on_partial=on_partial,
            on_frame=on_frame,
        )
    if source == "market_bias":
        # Uploaded Market Bias script: still use Bias grid optimizer.
        return run_bias_optimize(
            body,
            on_progress=on_progress,
            should_stop=should_stop,
            on_partial=on_partial,
            on_frame=on_frame,
        )
    raise ValueError(
        f"Bu script tester backtest desteklemiyor (al_source={source or 'yok'}). "
        "Şimdilik Market Bias veya ALMA_IU seçin."
    )


def chart_selected_combo(body: dict[str, Any]) -> dict[str, Any]:
    from app.services.bias_optimizer import (
        chart_bias_combo,
        get_job_frame,
        load_backtest_frame,
        resolve_tester_market,
    )
    from app.services.borsapy_client import is_borsapy_available, tradingview_auth_configured
    from app.services.fx_data import FX_BACKTEST_EXCHANGE
    from app.services.ticker_format import clean_fx_symbol, clean_us_symbol

    pine_id = body.get("pine_script_id")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    strategy = str(body.get("strategy") or params.get("strategy") or "").strip().lower()
    if not pine_id and strategy not in (ALMA_IU_SOURCE, "alma_iu"):
        return chart_bias_combo(body)

    raw_symbol = str(body.get("symbol") or "").strip().upper()
    market = resolve_tester_market(raw_symbol, body.get("market"))
    if market == "fx":
        symbol = clean_fx_symbol(raw_symbol)
    elif market == "nasdaq":
        symbol = clean_us_symbol(raw_symbol)
    else:
        symbol = raw_symbol
    timeframe = str(body.get("timeframe") or "15m").strip()
    period = str(body.get("period") or "60d").strip() or "60d"
    start_equity = float(body.get("start_equity") or 10000.0)
    job_id = str(body.get("job_id") or "").strip()
    df = get_job_frame(job_id) if job_id else None
    if df is None:
        if not is_borsapy_available():
            raise RuntimeError("borsapy yüklü değil")
        if not tradingview_auth_configured():
            raise RuntimeError("TradingView sessionid / sessionid_sign .env içinde yok")
        df = load_backtest_frame(symbol, timeframe, period, market=market)

    if pine_id:
        code, source, _name = _load_pine(int(pine_id))
    else:
        code, source = "", ALMA_IU_SOURCE
    if source == ALMA_IU_SOURCE or strategy in (ALMA_IU_SOURCE, "alma_iu"):
        if not code and pine_id:
            code, source, _name = _load_pine(int(pine_id))
        out = chart_alma_iu_combo(
            df, chart_tf=timeframe, pine_code=code or "// ALMA_IU", params=params, start_equity=start_equity
        )
        out["symbol"] = symbol
        out["market"] = market
        if market == "fx":
            out["tv_symbol"] = f"{FX_BACKTEST_EXCHANGE}:{symbol}"
        elif market == "nasdaq":
            from app.services.ticker_format import us_tv_exchange

            out["tv_symbol"] = f"{us_tv_exchange(raw_symbol, 'nasdaq')}:{symbol}"
        else:
            out["tv_symbol"] = symbol
        out["period"] = period
        return out
    return chart_bias_combo(body)
