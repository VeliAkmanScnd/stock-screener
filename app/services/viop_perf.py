"""Performans VIOP: track every VIOP signal from scheduled/alarm scans.

A signal is recorded when the alarm produces it (Telegram başarılı olsun olmasın).
An hourly job (Istanbul 09:00-19:00, Mon-Fri) walks the 15m bars since the
signal and works out the best move in the signal's direction, and whether TP
or SL was touched first.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy.exc import IntegrityError

from app.database import SessionLocal, ViopSignal
from app.services.bar_close import timeframe_seconds
from app.services.ticker_format import to_viop_continuous_symbol

logger = logging.getLogger(__name__)

ISTANBUL = ZoneInfo("Europe/Istanbul")
CHECK_TIMEFRAME = "15m"
# The 15m series covers ~60 days; stop following a signal well before that.
MAX_OPEN_DAYS = 30
FIRST_TARGET_PCT = 1.0
# Checks run 09:00-19:00 Istanbul; a few minutes of slack for the 19:00 job.
WINDOW_START_MIN = 9 * 60
WINDOW_END_MIN = 19 * 60 + 5


# ---------------------------------------------------------------------------
# Time window
# ---------------------------------------------------------------------------


def now_istanbul() -> datetime:
    """Naive Istanbul wall-clock."""
    return datetime.now(ISTANBUL).replace(tzinfo=None)


def in_check_window(now: datetime | None = None) -> bool:
    """Mon-Fri, 09:00-19:00 Istanbul. No checks once the market is closed."""
    now = now or now_istanbul()
    if now.weekday() > 4:
        return False
    minute_of_day = now.hour * 60 + now.minute
    return WINDOW_START_MIN <= minute_of_day <= WINDOW_END_MIN


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------


def _signal_close_time(signals: dict | None, timeframe: str | None) -> datetime | None:
    """Close of the signal bar as naive Istanbul time (bar_time is the bar open)."""
    raw = (signals or {}).get("bar_time") if isinstance(signals, dict) else None
    if not raw:
        return None
    try:
        ts = pd.Timestamp(raw)
    except (TypeError, ValueError):
        return None
    if ts is pd.NaT:
        return None
    if ts.tzinfo is None:
        ts = ts.tz_localize(ISTANBUL)
    else:
        ts = ts.tz_convert(ISTANBUL)
    close = ts + pd.Timedelta(seconds=timeframe_seconds(timeframe or CHECK_TIMEFRAME))
    return close.tz_localize(None).to_pydatetime()


def _finite(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def level_mode_from_config(config: dict | None) -> str:
    """Alarm exit mode: ``swing`` (Swing R/R) or ``pct`` (yüzde TP/SL)."""
    overrides = {}
    if isinstance(config, dict):
        raw = config.get("pine_input_overrides") or {}
        if isinstance(raw, dict):
            overrides = raw
    mode = str(overrides.get("exitMode") or overrides.get("exit_mode") or "").strip().lower()
    if mode in ("swing rr", "swing_rr", "swing"):
        return "swing"
    if mode.startswith("percent") or mode in ("%", "pct", "yüzde", "yuzde"):
        return "pct"
    return ""


def level_mode_label(mode: str | None) -> str:
    return {"swing": "Swing", "pct": "%"}.get(str(mode or "").strip().lower(), "")


def backfill_level_modes(rows: list[ViopSignal], db) -> None:
    """Fill Swing/% on older rows from the alarm that sent them. Once, then it sticks."""
    missing = [
        row for row in rows
        if not str(getattr(row, "level_mode", "") or "").strip() and row.scheduled_scan_id
    ]
    if not missing:
        return
    from app.database import ScheduledScan

    ids = {int(row.scheduled_scan_id) for row in missing}
    scans = db.query(ScheduledScan).filter(ScheduledScan.id.in_(ids)).all()
    modes: dict[int, str] = {}
    for scan in scans:
        try:
            cfg = json.loads(scan.config_json or "{}")
        except json.JSONDecodeError:
            cfg = {}
        modes[int(scan.id)] = level_mode_from_config(cfg if isinstance(cfg, dict) else {})
    changed = False
    for row in missing:
        mode = modes.get(int(row.scheduled_scan_id), "")
        if mode:
            row.level_mode = mode
            changed = True
    if changed:
        db.commit()


def reverse_exit_enabled(config: dict | None) -> bool:
    """Alarm's ``reverse_exit`` pine input. Missing means on, matching the script default."""
    from app.services.pine_bias_ts import _as_bool

    overrides = {}
    if isinstance(config, dict):
        raw = config.get("pine_input_overrides") or {}
        if isinstance(raw, dict):
            overrides = raw
    if "reverse_exit" not in overrides:
        return True
    return _as_bool(overrides.get("reverse_exit"), True)


def _open_signals(db, contract: str) -> list[ViopSignal]:
    return (
        db.query(ViopSignal)
        .filter(ViopSignal.status == "open", ViopSignal.symbol == contract)
        .all()
    )


def viop_signal_conflict(symbol: str, direction: str, *, reverse_exit: bool) -> str:
    """How an open position on the same contract treats this signal.

    ``ok`` no open position. ``same`` already open this way, drop it.
    ``blocked`` opposite is open and reverse is off. ``flip`` opposite is open
    and reverse is on: send, then close the old row.
    """
    contract = to_viop_continuous_symbol(symbol)
    side = str(direction or "").strip().upper()
    if not contract or side not in ("AL", "SAT"):
        return "ok"
    db = SessionLocal()
    try:
        opens = _open_signals(db, contract)
        if not opens:
            return "ok"
        if any(str(row.direction or "").upper() == side for row in opens):
            return "same"
        return "flip" if reverse_exit else "blocked"
    except Exception:
        logger.exception("VIOP açık poz kontrolü başarısız, sinyal geçti")
        return "ok"
    finally:
        db.close()


def close_open_as_reverse(symbol: str) -> int:
    """Close still-open rows of this contract because a reverse signal went out."""
    contract = to_viop_continuous_symbol(symbol)
    if not contract:
        return 0
    db = SessionLocal()
    try:
        opens = _open_signals(db, contract)
        if not opens:
            return 0
        now = now_istanbul().replace(microsecond=0)
        for row in opens:
            row.status = "reverse"
            row.closed_at = now
        db.commit()
        logger.info("VIOP reverse: %s açık %d poz kapatıldı", contract, len(opens))
        return len(opens)
    except Exception:
        db.rollback()
        logger.exception("VIOP reverse kapatma başarısız")
        return 0
    finally:
        db.close()


def record_viop_signals(
    *,
    scheduled_scan_id: int | None,
    user_id: int,
    source_label: str,
    timeframe: str | None,
    universe: str,
    custom_source_universe: str | None,
    results: list[dict] | None,
    success_pct: float | None = None,
    level_mode: str | None = None,
    status: str = "open",
) -> int:
    """Store the VIOP signals in ``results``. Returns how many rows were added.

    Called when the alarm produces a signal — Telegram delivery is not required.
    ``status="notification"`` records a signal that was not opened (already in a
    position). Those rows are closed immediately and are not tracked for TP/SL.
    Safe to call twice for the same signal: a bar is stored once per
    alarm/contract/direction.
    """
    from app.services.telegram_service import (
        _is_viop_scan,
        _signal_direction,
        compute_signal_levels,
    )

    if not results or not _is_viop_scan(universe, custom_source_universe, results):
        return 0

    tf = (timeframe or CHECK_TIMEFRAME).strip().lower()
    notice = status == "notification"
    added = 0
    db = SessionLocal()
    try:
        for row in results:
            signals = row.get("signals") if isinstance(row.get("signals"), dict) else {}
            direction = _signal_direction(signals)
            price = _finite(row.get("price"))
            symbol = to_viop_continuous_symbol(str(row.get("symbol") or ""))
            if direction is None or price is None or price <= 0 or not symbol:
                continue
            giris, tp, sl = compute_signal_levels(price, direction, signals)
            entry = giris if giris is not None else price
            signal_at = _signal_close_time(signals, tf) or now_istanbul().replace(microsecond=0)
            bar_key = str(signals.get("bar_time") or signal_at.isoformat())[:40]
            exists = (
                db.query(ViopSignal.id)
                .filter(
                    ViopSignal.scheduled_scan_id == scheduled_scan_id,
                    ViopSignal.symbol == symbol,
                    ViopSignal.direction == direction,
                    ViopSignal.bar_key == bar_key,
                )
                .first()
            )
            if exists:
                continue
            db.add(
                ViopSignal(
                    user_id=int(user_id),
                    scheduled_scan_id=scheduled_scan_id,
                    source_label=str(source_label or "")[:255],
                    symbol=symbol,
                    direction=direction,
                    timeframe=tf,
                    bar_key=bar_key,
                    signal_at=signal_at,
                    success_pct=_finite(success_pct),
                    level_mode=level_mode_from_config(
                        {"pine_input_overrides": {"exitMode": level_mode}}
                    ),
                    entry_price=float(entry),
                    tp_price=float(tp),
                    sl_price=float(sl),
                    current_price=float(price),
                    max_change_pct=0.0,
                    reached_1pct=False,
                    status="notification" if notice else "open",
                    closed_at=signal_at if notice else None,
                )
            )
            try:
                db.commit()
                added += 1
            except IntegrityError:
                db.rollback()
        return added
    except Exception:
        db.rollback()
        logger.exception("VIOP performans kaydı yazılamadı")
        return added
    finally:
        db.close()


def _payload_telegram_count(payload: dict[str, Any], hit_count: int) -> int:
    if "telegram_sent_count" in payload:
        try:
            return max(0, int(payload.get("telegram_sent_count") or 0))
        except (TypeError, ValueError):
            return 0
    if payload.get("telegram_sent") and hit_count > 0:
        return 1
    return 0


def backfill_missed_telegram_signals(*, days: int | None = 45) -> dict[str, Any]:
    """Özet’te görünen ama Telegram’a gitmeyen VIOP sinyallerini tabloya yaz.

    ScanRun sonuçlarından okur; aynı bar_key zaten varsa atlar. Stacked
    sinyaller sonrasında notification’a çekilir.
    """
    from app.database import ScanRun, ScheduledScan
    from app.services.telegram_service import _is_viop_scan

    db = SessionLocal()
    stats = {
        "runs_scanned": 0,
        "runs_missed": 0,
        "added": 0,
        "reclassified": 0,
        "error": None,
    }
    try:
        q = (
            db.query(ScanRun)
            .filter(
                ScanRun.match_count > 0,
                ScanRun.status.notin_(("error", "running")),
            )
            .order_by(ScanRun.started_at.asc(), ScanRun.id.asc())
        )
        if days and days > 0:
            cutoff = datetime.utcnow() - timedelta(days=int(days))
            q = q.filter(ScanRun.started_at >= cutoff)
        runs = q.all()
        stats["runs_scanned"] = len(runs)
        if not runs:
            return stats

        scan_ids = {int(r.scheduled_scan_id) for r in runs if r.scheduled_scan_id}
        scans = {
            int(s.id): s
            for s in db.query(ScheduledScan).filter(ScheduledScan.id.in_(scan_ids)).all()
        }

        for run in runs:
            try:
                payload = json.loads(run.results_json or "{}")
            except json.JSONDecodeError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            results = payload.get("results")
            if not isinstance(results, list) or not results:
                continue
            hit_count = len(results)
            if _payload_telegram_count(payload, hit_count) > 0:
                continue
            sched = scans.get(int(run.scheduled_scan_id)) if run.scheduled_scan_id else None
            if sched is None:
                continue
            try:
                config = json.loads(sched.config_json or "{}")
            except json.JSONDecodeError:
                config = {}
            if not isinstance(config, dict):
                config = {}
            universe = str(payload.get("universe") or config.get("universe") or "")
            custom = payload.get("custom_source_universe")
            if custom is None:
                custom = config.get("custom_source_universe")
            timeframe = str(payload.get("timeframe") or config.get("timeframe") or CHECK_TIMEFRAME)
            if not _is_viop_scan(universe, custom, results):
                continue
            stats["runs_missed"] += 1
            added = record_viop_signals(
                scheduled_scan_id=int(sched.id),
                user_id=int(sched.user_id),
                source_label=str(sched.name or ""),
                timeframe=timeframe,
                universe=universe,
                custom_source_universe=custom,
                results=results,
                success_pct=config.get("success_pct"),
                level_mode=level_mode_from_config(config),
            )
            stats["added"] += int(added or 0)

        # record_viop_signals başka session’da commit eder; burada yeniden oku.
        db.expire_all()
        stats["reclassified"] = int(reclassify_stacked_signals(db) or 0)
        return stats
    except Exception as exc:
        logger.exception("VIOP missed-TG backfill başarısız")
        stats["error"] = str(exc)
        return stats
    finally:
        db.close()


_MISSED_TG_BACKFILL_MARKER = "viop_missed_tg_backfill_v1.done"


def run_missed_tg_backfill_once() -> None:
    """Deploy sonrası bir kez: TG’ye gitmeyen VIOP sinyallerini Performans VIOP’a yaz."""
    from app.config import STORAGE_DIR

    marker = STORAGE_DIR / _MISSED_TG_BACKFILL_MARKER
    if marker.exists():
        return
    stats = backfill_missed_telegram_signals(days=60)
    logger.info("VIOP missed-TG backfill: %s", stats)
    if not stats.get("error"):
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(datetime.now().isoformat(), encoding="utf-8")
        except OSError:
            logger.exception("VIOP missed-TG backfill işareti yazılamadı")
        try:
            price_stats = update_open_signals(force=True)
            logger.info("VIOP missed-TG sonrası fiyat: %s", price_stats)
        except Exception:
            logger.exception("VIOP missed-TG sonrası fiyat güncellemesi atlandı")


_BACKFILL_PRICE_MARKER = "viop_backfill_price_refresh_v1.done"


def run_backfill_price_refresh_once() -> None:
    """One-shot: recompute current/max-change for open rows after sent_time fix."""
    from app.config import STORAGE_DIR

    marker = STORAGE_DIR / _BACKFILL_PRICE_MARKER
    if marker.exists():
        return
    stats = update_open_signals(force=True)
    logger.info("VIOP backfill fiyat yenileme: %s", stats)
    if not stats.get("error"):
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(datetime.now().isoformat(), encoding="utf-8")
        except OSError:
            logger.exception("VIOP backfill fiyat işareti yazılamadı")


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


# A signal is sent about a minute after its bar closes, i.e. a minute into the
# next bar. That bar still counts; a bar that was already well under way when the
# card went out does not (those moves happened before the trader was in).
ENTRY_GRACE = timedelta(minutes=3)


def sent_time(sig: ViopSignal) -> datetime | None:
    """When the card went out, as naive Istanbul time (``created_at`` is UTC).

    Backfill / delayed inserts write the row long after the signal bar. For those
    we track from ``signal_at``, otherwise max-change/TP/SL would start from the
    insert day and look empty.
    """
    created = sig.created_at
    if created is None:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=ZoneInfo("UTC"))
    sent = created.astimezone(ISTANBUL).replace(tzinfo=None)
    signal_at = sig.signal_at
    if signal_at is not None and sent > signal_at + timedelta(hours=1):
        return signal_at
    return sent


def first_tracked_bar(
    signal_at: datetime,
    sent_at: datetime | None,
    timeframe: str = CHECK_TIMEFRAME,
) -> pd.Timestamp:
    """Open time of the first bar whose moves count for the signal.

    Tracking starts when the signal was actually sent (never before the signal
    bar closed). The bar containing that moment counts only if the card went out
    within ``ENTRY_GRACE`` of its open; otherwise the next bar is the first.
    """
    start = signal_at if sent_at is None or sent_at < signal_at else sent_at
    secs = timeframe_seconds(timeframe)
    ts = pd.Timestamp(start)
    opened = ts.floor(f"{secs}s")
    if ts - opened <= ENTRY_GRACE:
        return opened
    return opened + pd.Timedelta(seconds=secs)


def evaluate_signal(
    *,
    direction: str,
    entry: float,
    tp: float,
    sl: float,
    signal_at: datetime,
    frame: pd.DataFrame | None,
    timeframe: str = CHECK_TIMEFRAME,
    now: datetime | None = None,
    sent_at: datetime | None = None,
) -> dict[str, Any] | None:
    """Walk the bars after the signal was sent. Returns field updates, or None without data.

    Max change is the best price move in the signal's direction as a signed %
    (negative for SAT), 0 if price never moved that way. Inside one bar the
    order of high and low is unknown, so a bar that touches the stop counts as
    stopped first: its favorable move is not credited. Bars that finished
    before the signal was sent are ignored (see ``first_tracked_bar``).
    """
    if frame is None or len(frame) == 0 or not entry:
        return None
    sell = str(direction).strip().upper() == "SAT"
    step = pd.Timedelta(seconds=timeframe_seconds(timeframe))
    now = now or now_istanbul()

    bars = frame[frame.index >= first_tracked_bar(signal_at, sent_at, timeframe)]
    out: dict[str, Any] = {
        "current_price": float(frame["Close"].iloc[-1]),
        "max_change_pct": 0.0,
        "reached_1pct": False,
        "status": "open",
        "closed_at": None,
    }
    if len(bars) == 0:
        return out

    best = 0.0
    reached = False
    for idx, bar in bars.iterrows():
        high = _finite(bar.get("High"))
        low = _finite(bar.get("Low"))
        if high is None or low is None:
            continue
        adverse_hit = high >= sl if sell else low <= sl
        close_at = min((pd.Timestamp(idx) + step).to_pydatetime(), now)
        if adverse_hit:
            out["status"] = "sl"
            out["closed_at"] = close_at
            break
        fav_price = low if sell else high
        change = (fav_price / entry - 1.0) * 100.0
        best = min(best, change) if sell else max(best, change)
        if abs(best) >= FIRST_TARGET_PCT:
            reached = True
        target_hit = low <= tp if sell else high >= tp
        if target_hit:
            out["status"] = "tp"
            out["closed_at"] = close_at
            break

    out["max_change_pct"] = round(best, 2)
    out["reached_1pct"] = reached
    return out


# ---------------------------------------------------------------------------
# Hourly update
# ---------------------------------------------------------------------------


def update_open_signals(*, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
    """Refresh every open signal. ``force`` skips the 09:00-19:00 window check."""
    now = now or now_istanbul()
    if not force and not in_check_window(now):
        return {"skipped": "window", "checked": 0}

    stats: dict[str, Any] = {"checked": 0, "closed": 0, "expired": 0, "no_data": 0}
    db = SessionLocal()
    try:
        open_rows = db.query(ViopSignal).filter(ViopSignal.status == "open").all()
        if not open_rows:
            return stats

        horizon = now - timedelta(days=MAX_OPEN_DAYS)
        live: list[ViopSignal] = []
        for sig in open_rows:
            if sig.signal_at < horizon:
                sig.status = "expired"
                sig.closed_at = now
                stats["expired"] += 1
            else:
                live.append(sig)
        db.commit()
        if not live:
            return stats

        symbols = sorted({s.symbol for s in live})
        # The download can take a while; do not hold a DB connection meanwhile.
        db.rollback()
        from app.services.viop_data import fetch_ohlcv_batch_viop

        frames = fetch_ohlcv_batch_viop(symbols, CHECK_TIMEFRAME)

        for sig in live:
            frame = frames.get(sig.symbol)
            result = evaluate_signal(
                direction=sig.direction,
                entry=sig.entry_price,
                tp=sig.tp_price,
                sl=sig.sl_price,
                signal_at=sig.signal_at,
                sent_at=sent_time(sig),
                frame=frame,
                timeframe=CHECK_TIMEFRAME,
                now=now,
            )
            sig.last_checked_at = now
            if result is None:
                stats["no_data"] += 1
                continue
            sig.current_price = result["current_price"]
            sig.max_change_pct = result["max_change_pct"]
            sig.reached_1pct = bool(result["reached_1pct"])
            sig.status = result["status"]
            sig.closed_at = result["closed_at"]
            stats["checked"] += 1
            if sig.status != "open":
                stats["closed"] += 1
        db.commit()
        return stats
    except Exception:
        db.rollback()
        logger.exception("VIOP performans güncellemesi başarısız")
        stats["error"] = True
        return stats
    finally:
        db.close()


def recheck_closed_signals(*, days: int = 14, now: datetime | None = None) -> dict[str, int]:
    """Re-walk TP/SL rows of the last ``days`` days with the current start rule.

    Rows closed or credited with a 1% move by bars that finished before the card
    was sent are corrected (and reopened when the "stop" was such a bar).
    """
    now = now or now_istanbul()
    stats = {"rechecked": 0, "changed": 0, "skipped": 0}
    db = SessionLocal()
    try:
        rows = (
            db.query(ViopSignal)
            .filter(ViopSignal.status.in_(("tp", "sl")), ViopSignal.signal_at >= now - timedelta(days=days))
            .all()
        )
        if not rows:
            return stats
        symbols = sorted({r.symbol for r in rows})
        db.rollback()
        from app.services.viop_data import fetch_ohlcv_batch_viop

        frames = fetch_ohlcv_batch_viop(symbols, CHECK_TIMEFRAME)
        for sig in rows:
            frame = frames.get(sig.symbol)
            first = first_tracked_bar(sig.signal_at, sent_time(sig), CHECK_TIMEFRAME)
            # Never rewrite a row from data that does not reach back to its start.
            if frame is None or len(frame) == 0 or pd.Timestamp(frame.index[0]) > first:
                stats["skipped"] += 1
                continue
            result = evaluate_signal(
                direction=sig.direction,
                entry=sig.entry_price,
                tp=sig.tp_price,
                sl=sig.sl_price,
                signal_at=sig.signal_at,
                sent_at=sent_time(sig),
                frame=frame,
                timeframe=CHECK_TIMEFRAME,
                now=now,
            )
            if result is None:
                stats["skipped"] += 1
                continue
            stats["rechecked"] += 1
            before = (sig.status, round(float(sig.max_change_pct or 0.0), 2), bool(sig.reached_1pct))
            after = (result["status"], result["max_change_pct"], bool(result["reached_1pct"]))
            if before == after:
                continue
            stats["changed"] += 1
            sig.status = result["status"]
            sig.max_change_pct = result["max_change_pct"]
            sig.reached_1pct = bool(result["reached_1pct"])
            sig.closed_at = result["closed_at"]
            if sig.status == "open":
                sig.current_price = result["current_price"]
                sig.last_checked_at = now
        db.commit()
        return stats
    except Exception:
        db.rollback()
        logger.exception("VIOP performans yeniden kontrolü başarısız")
        stats["error"] = 1
        return stats
    finally:
        db.close()


_START_FIX_MARKER = "viop_perf_start_fix_v1.done"


def run_start_fix_once() -> None:
    """One-time pass after deploying the "count only after the signal was sent" rule."""
    from app.config import STORAGE_DIR

    marker = STORAGE_DIR / _START_FIX_MARKER
    if marker.exists():
        return
    stats = recheck_closed_signals()
    logger.info("VIOP performans başlangıç düzeltmesi: %s", stats)
    if not stats.get("error"):
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(datetime.now().isoformat(), encoding="utf-8")
        except OSError:
            logger.exception("VIOP performans düzeltme işareti yazılamadı")


def run_viop_perf_update() -> None:
    """Scheduler entry point."""
    stats = update_open_signals()
    if stats.get("skipped"):
        logger.info("VIOP performans: seans dışı, atlandı")
        return
    logger.info(
        "VIOP performans: checked=%s closed=%s expired=%s no_data=%s",
        stats.get("checked"),
        stats.get("closed"),
        stats.get("expired"),
        stats.get("no_data"),
    )


# ---------------------------------------------------------------------------
# Table view
# ---------------------------------------------------------------------------


def _display_contract(symbol: str) -> str:
    s = str(symbol or "").upper()
    return s[:-2] if s.endswith("1!") else s


def _round_price(value: float | None) -> float | None:
    return None if value is None else round(float(value), 2)


def stop_loss_pct(direction: str, entry: float | None, sl: float | None) -> float | None:
    """Signed % from entry to the stop. Negative is a loss. None without prices."""
    if entry is None or sl is None or not entry:
        return None
    change = (float(sl) - float(entry)) / float(entry) * 100.0
    if str(direction or "").strip().upper() == "SAT":
        change = -change
    return round(change, 2)


def row_outcome(status: str, reached_1pct: bool) -> dict[str, str]:
    """Colours of the desk table.

    The row colour is only the position against the Telegram TP and stop:
    green when that TP price was touched, orange when price first moved 1% and
    then stopped, red when it stopped without the 1%. A 1% move by itself never
    colours the row; it only colours the %1 cell, so an open trade that has not
    reached its TP stays unfilled.
    """
    one = "good" if reached_1pct else ""
    if status == "tp":
        return {"row": "good", "one_pct": one, "result": "good"}
    if status == "sl":
        return {"row": "mixed" if reached_1pct else "bad", "one_pct": one, "result": "bad"}
    return {"row": "", "one_pct": one, "result": ""}


def signal_view(sig: ViopSignal, now: datetime | None = None) -> dict[str, Any]:
    now = now or now_istanbul()
    notice = sig.status == "notification"
    end = sig.closed_at or now
    days = None if notice else max(1, (end.date() - sig.signal_at.date()).days + 1)
    outcome = {"row": "notice", "one_pct": "", "result": ""} if notice else row_outcome(
        sig.status, bool(sig.reached_1pct)
    )
    is_open = sig.status == "open"
    return {
        "id": sig.id,
        "date": sig.signal_at.strftime("%d.%m.%Y"),
        "time": sig.signal_at.strftime("%H:%M"),
        "contract": _display_contract(sig.symbol),
        "direction": sig.direction,
        "level_mode": str(getattr(sig, "level_mode", "") or "").strip().lower(),
        "level_label": level_mode_label(getattr(sig, "level_mode", "")),
        "success_pct": sig.success_pct,
        "entry": _round_price(sig.entry_price),
        "tp": _round_price(sig.tp_price),
        "sl": _round_price(sig.sl_price),
        # The desk table leaves this blank once the position is closed.
        "current": _round_price(sig.current_price) if is_open else None,
        "max_change_pct": None if notice else round(float(sig.max_change_pct or 0.0), 2),
        "stop_pct": stop_loss_pct(sig.direction, sig.entry_price, sig.sl_price) if sig.status == "sl" else None,
        "days": days,
        "status": sig.status,
        "reached_1pct": False if notice else bool(sig.reached_1pct),
        "row_class": outcome["row"],
        "one_pct_class": outcome["one_pct"],
        "result_class": outcome["result"],
        "source": sig.source_label,
        "last_checked": sig.last_checked_at.strftime("%d.%m.%Y %H:%M") if sig.last_checked_at else None,
        "iso": sig.signal_at.strftime("%Y-%m-%dT%H:%M"),
    }


def _still_open_at(prev: ViopSignal, row: ViopSignal) -> bool:
    """True when ``prev`` had not closed yet at the moment ``row`` arrived."""
    if prev.status == "notification":
        return False
    if (prev.signal_at, prev.id or 0) >= (row.signal_at, row.id or 0):
        return False
    if prev.closed_at is None:
        return True
    return prev.closed_at > row.signal_at


def _reverse_enabled_by_scan(db, scan_ids: set[int]) -> dict[int, bool]:
    from app.database import ScheduledScan

    if not scan_ids:
        return {}
    scans = db.query(ScheduledScan).filter(ScheduledScan.id.in_(scan_ids)).all()
    flags: dict[int, bool] = {}
    for scan in scans:
        try:
            cfg = json.loads(scan.config_json or "{}")
        except json.JSONDecodeError:
            cfg = {}
        flags[int(scan.id)] = reverse_exit_enabled(cfg if isinstance(cfg, dict) else {})
    return flags


def reclassify_stacked_signals(db) -> int:
    """Turn signals that arrived on top of an open position into notifications.

    A later signal in the same direction is always a notice. The opposite
    direction is a notice only when that alarm's reverse setting is off; with
    reverse on it stays a real signal. Runs again safely: a notice is not a position.
    """
    rows = (
        db.query(ViopSignal)
        .order_by(ViopSignal.symbol, ViopSignal.signal_at, ViopSignal.id)
        .all()
    )
    scan_ids = {int(row.scheduled_scan_id) for row in rows if row.scheduled_scan_id}
    reverse_on = _reverse_enabled_by_scan(db, scan_ids)
    live: dict[str, list[ViopSignal]] = {}
    changed = 0
    for row in rows:
        if row.status == "notification":
            continue
        earlier = [prev for prev in live.get(row.symbol, []) if _still_open_at(prev, row)]
        same = any(prev.direction == row.direction for prev in earlier)
        opposite = any(prev.direction != row.direction for prev in earlier)
        scan_id = int(row.scheduled_scan_id) if row.scheduled_scan_id else None
        allows_reverse = reverse_on.get(scan_id, True) if scan_id is not None else True
        if same or (opposite and not allows_reverse):
            row.status = "notification"
            row.closed_at = row.signal_at
            row.reached_1pct = False
            row.max_change_pct = 0.0
            changed += 1
            continue
        live.setdefault(row.symbol, []).append(row)
    if changed:
        db.commit()
    return changed


OUTCOME_FILTERS = ("good", "mixed", "bad", "open", "notification")


def _parse_day(value: str | None):
    text = (value or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def filter_views(
    views: list[dict[str, Any]],
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    contract: str | None = None,
    direction: str | None = None,
    min_success: float | None = None,
    one_pct: str | None = None,
    outcome: str | None = None,
    level: str | None = None,
) -> list[dict[str, Any]]:
    """Column filters of the table. Empty values do not filter.

    date_from / date_to : signal date, inclusive, YYYY-MM-DD
    contract            : contains, case-insensitive; "thyao, garan" matches either
    direction           : AL | SAT
    min_success         : Başarı at least this; rows without a value are dropped
    one_pct             : "yes" reached 1%, "no" did not
    outcome             : good | mixed | bad (row colour) | open | notification
    level               : swing | pct (how the Telegram TP/SL was built)
    """
    start = _parse_day(date_from)
    end = _parse_day(date_to)
    wanted = [p.strip().upper() for p in (contract or "").replace(";", ",").split(",") if p.strip()]
    side = (direction or "").strip().upper()
    one = (one_pct or "").strip().lower()
    kind = (outcome or "").strip().lower()
    mode = (level or "").strip().lower()

    out: list[dict[str, Any]] = []
    for v in views:
        day = datetime.strptime(v["iso"][:10], "%Y-%m-%d").date()
        if start and day < start:
            continue
        if end and day > end:
            continue
        if wanted and not any(w in v["contract"].upper() for w in wanted):
            continue
        if side in ("AL", "SAT") and v["direction"] != side:
            continue
        if mode in ("swing", "pct") and v.get("level_mode") != mode:
            continue
        if min_success is not None:
            if v["success_pct"] is None or float(v["success_pct"]) < min_success:
                continue
        if one == "yes" and not v["reached_1pct"]:
            continue
        if one == "no" and v["reached_1pct"]:
            continue
        if kind in ("open", "notification") and v["status"] != kind:
            continue
        if kind in ("good", "mixed", "bad") and v["row_class"] != kind:
            continue
        out.append(v)
    return out


def summarize(views: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts for the rows currently shown.

    ``success_rate`` is the share of closed trades (TP or stop) that reached
    the Telegram TP. Open trades and notifications stay out of the rate.
    """
    notices = sum(1 for v in views if v["status"] == "notification")
    wins = sum(1 for v in views if v["status"] == "tp")
    losses = sum(1 for v in views if v["status"] == "sl")
    decided = wins + losses
    return {
        "total": len(views),
        "signals": len(views) - notices,
        "notices": notices,
        "open": sum(1 for v in views if v["status"] == "open"),
        "good": sum(1 for v in views if v["row_class"] == "good"),
        "mixed": sum(1 for v in views if v["row_class"] == "mixed"),
        "bad": sum(1 for v in views if v["row_class"] == "bad"),
        "wins": wins,
        "decided": decided,
        "success_rate": round(wins / decided * 100, 1) if decided else None,
    }
