"""Execute scheduled scans and persist results."""

from __future__ import annotations

import heapq
import itertools
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.database import AlarmBarMark, ScanRun, ScanSignalLast, ScheduledScan, SessionLocal
from app.services.email_service import send_tv_list_email
from app.services.alarm_service import is_alarm_config
from app.services.telegram_service import send_telegram_scan_result, telegram_configured
from app.services.scan_executor import execute_scan_config
from app.services.schedule_helpers import (
    WINDOW_INTERVAL_MINUTES,
    min_run_interval_seconds,
    normalize_schedule_type,
)

logger = logging.getLogger(__name__)

# Same-minute scans run together. Start order is VIOP, then BIST, then Nasdaq,
# but a still-running scan does not hold the next one (a long BIST/Nasdaq must
# not push the following VIOP past its slot). The same schedule may start the
# next bar while its previous bar is still running, so a slow pass does not
# swallow the following close. Two passes at once is the cap.
_UNIVERSE_PRIORITY = {
    "viop": 0,
    "fx": 0,
    "bist": 1,
    "nasdaq": 2,
    "nasdaq_all": 2,
    "nyse": 3,
    "sp500": 4,
    "all_us": 5,
    "binance": 6,
    "custom": 7,
}
# Cron threads for the same minute start a few hundred ms apart. Wait so the
# whole group is on the heap before the first scan is chosen.
_COALESCE_SEC = 2.0
# Brief gap so VIOP's first requests leave before BIST and Nasdaq start.
_START_GAP_SEC = 0.4

_worker_running = False
_queue_lock = threading.Lock()
_pending_heap: list[tuple[int, int, int]] = []  # (priority, seq, scheduled_id)
_pending_meta: dict[int, dict[str, bool]] = {}  # id -> {force, bypass_min_gap}
_seq = itertools.count()

_RACE_WINDOW = timedelta(minutes=3)
_STALE_RUNNING = timedelta(minutes=45)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _utc_now() -> datetime:
    try:
        from app.utils.datetime_fmt import effective_utc_now

        return effective_utc_now()
    except Exception:
        return datetime.now(timezone.utc)


def _utc_now_naive() -> datetime:
    return _utc_now().replace(tzinfo=None)


def _priority_base(universe: str, name: str) -> int:
    """1 VIOP, 2 BIST, 3 Nasdaq. Lower return value runs first."""
    if universe == "viop" or "viop" in name:
        return 0
    if universe == "bist" or name.startswith("bist") or " bist" in f" {name}":
        return 1
    if universe.startswith("nasdaq") or "nasdaq" in name or name.startswith("nas"):
        return 2
    return _UNIVERSE_PRIORITY.get(universe, 40)


def _schedule_priority(sched: ScheduledScan | None, scheduled_id: int = 0) -> int:
    """VIOP, then BIST, then Nasdaq. Same market stays in id order."""
    if sched is None:
        return 50 + max(0, scheduled_id)
    try:
        cfg = json.loads(sched.config_json or "{}")
    except json.JSONDecodeError:
        cfg = {}
    universe = str(cfg.get("custom_source_universe") or cfg.get("universe") or "").strip().lower()
    name = (sched.name or "").strip().lower()
    return _priority_base(universe, name) * 1000 + int(sched.id)


def cleanup_stale_running_scans(
    max_age: timedelta | None = None,
    *,
    protect_schedule_ids: set[int] | None = None,
) -> int:
    """Mark orphan 'running' rows as error so schedules are not blocked after restart.

    Also clears rows whose started_at is in the future (clock-skew leftovers) —
    those would otherwise look 'young' forever and block the schedule.
    """
    # max_age=0 → clear every running row not in protect set (use on process start).
    age_limit = max_age if max_age is not None else timedelta(minutes=10)
    protected = protect_schedule_ids or set()
    db = SessionLocal()
    try:
        now = _utc_now()
        now_naive = now.replace(tzinfo=None)
        rows = (
            db.query(ScanRun)
            .filter(ScanRun.status == "running")
            .order_by(ScanRun.started_at.asc())
            .all()
        )
        fixed = 0
        for row in rows:
            sid = int(row.scheduled_scan_id) if row.scheduled_scan_id is not None else None
            if sid is not None and sid in protected:
                continue
            started = _as_utc(row.started_at) if row.started_at else None
            if started is not None and age_limit > timedelta(0):
                age = now - started
                # Keep a fresh run. A couple of minutes in the future is clock
                # jitter; only a clearly future timestamp is a stuck leftover.
                if -timedelta(minutes=2) <= age < age_limit:
                    continue
            row.status = "error"
            row.finished_at = now_naive
            row.error_message = "Kesildi: süreç yeniden başladı veya tarama takıldı"
            fixed += 1
            sched = (
                db.query(ScheduledScan)
                .filter(ScheduledScan.id == row.scheduled_scan_id)
                .first()
            )
            if sched and (sched.last_status or "") == "running":
                sched.last_status = "error"
                sched.last_error = row.error_message
                sched.last_run_at = now_naive
            try:
                from app.services.scan_jobs import clear_schedule_progress

                if sid is not None:
                    clear_schedule_progress(sid)
            except Exception:
                pass
        if fixed:
            db.commit()
            logger.warning("Cleared %s stale running ScanRun row(s)", fixed)
        return fixed
    except Exception:
        logger.exception("Failed to clear stale running scans")
        db.rollback()
        return 0
    finally:
        db.close()


def _started_before_current_slot(schedule_type: str | None, started_at: datetime, now: datetime) -> bool:
    """True when ``started_at`` belongs to an earlier bar than ``now``."""
    interval = WINDOW_INTERVAL_MINUTES.get(normalize_schedule_type(schedule_type))
    if not interval:
        return False
    tz = ZoneInfo("Europe/Istanbul")
    local_now = _as_utc(now).astimezone(tz)
    midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    minutes = local_now.hour * 60 + local_now.minute
    slot_start = midnight + timedelta(minutes=(minutes // interval) * interval)
    return _as_utc(started_at).astimezone(tz) < slot_start


def _duplicate_skip_reason(
    db: Session,
    sched: ScheduledScan,
    *,
    force: bool,
    bypass_min_gap: bool = False,
) -> str | None:
    if force:
        return None

    now = _utc_now()
    now_naive = now.replace(tzinfo=None)
    running = (
        db.query(ScanRun)
        .filter(
            ScanRun.scheduled_scan_id == sched.id,
            ScanRun.status == "running",
        )
        .order_by(ScanRun.started_at.desc())
        .first()
    )
    if running and running.started_at:
        age = now - _as_utc(running.started_at)
        # Future started_at (clock skew) or older than grace → cut and continue.
        if age < timedelta(0) or age >= _STALE_RUNNING:
            running.status = "error"
            running.finished_at = now_naive
            running.error_message = "Kesildi: takılı running kaydı"
            logger.warning(
                "Marked stale running ScanRun #%s for schedule %s",
                running.id,
                sched.id,
            )
        elif _started_before_current_slot(sched.schedule_type, running.started_at, now):
            others = (
                db.query(ScanRun)
                .filter(
                    ScanRun.scheduled_scan_id == sched.id,
                    ScanRun.status == "running",
                    ScanRun.id != running.id,
                )
                .count()
            )
            if others:
                return f"already running (run #{running.id})"
            logger.info(
                "Schedule %s is still on the previous bar (run #%s); starting this bar",
                sched.id,
                running.id,
            )
        else:
            return f"already running (run #{running.id})"
    elif running:
        running.status = "error"
        running.finished_at = now_naive
        running.error_message = "Kesildi: takılı running kaydı"

    recent = (
        db.query(ScanRun)
        .filter(
            ScanRun.scheduled_scan_id == sched.id,
            ScanRun.started_at >= now_naive - _RACE_WINDOW,
        )
        .first()
    )
    if recent and not _started_before_current_slot(
        sched.schedule_type, recent.started_at, now
    ):
        return f"started recently (run #{recent.id})"

    if bypass_min_gap:
        return None

    min_gap_sec = min_run_interval_seconds(sched.schedule_type)
    if min_gap_sec > 0 and sched.last_run_at:
        since = now - _as_utc(sched.last_run_at)
        if since < timedelta(seconds=min_gap_sec):
            return f"last run {int(since.total_seconds())}s ago"

    return None


def _enqueue_scheduled_scan(
    scheduled_id: int,
    *,
    force: bool = False,
    bypass_min_gap: bool = False,
) -> None:
    db = SessionLocal()
    try:
        sched = db.query(ScheduledScan).filter(ScheduledScan.id == scheduled_id).first()
        priority = _schedule_priority(sched, scheduled_id)
        name = (sched.name if sched else "") or f"#{scheduled_id}"
    finally:
        db.close()

    with _queue_lock:
        meta = _pending_meta.get(scheduled_id)
        if meta is not None:
            # Already queued: keep highest urgency flags.
            meta["force"] = bool(meta.get("force") or force)
            meta["bypass_min_gap"] = bool(meta.get("bypass_min_gap") or bypass_min_gap)
            logger.info("Scheduled scan %s already queued — flags refreshed", scheduled_id)
            return
        _pending_meta[scheduled_id] = {
            "force": bool(force),
            "bypass_min_gap": bool(bypass_min_gap),
        }
        heapq.heappush(_pending_heap, (priority, next(_seq), scheduled_id))
    try:
        from app.services.scan_jobs import begin_schedule_progress

        begin_schedule_progress(scheduled_id, name=name, queued=False)
    except Exception:
        pass
    logger.info(
        "Scheduled scan %s queued (priority=%s, force=%s)",
        scheduled_id,
        priority,
        force,
    )


def _dequeue_next() -> tuple[int, bool, bool] | None:
    with _queue_lock:
        while _pending_heap:
            _priority, _seq_n, scheduled_id = heapq.heappop(_pending_heap)
            meta = _pending_meta.pop(scheduled_id, None)
            if meta is None:
                continue
            return (
                scheduled_id,
                bool(meta.get("force")),
                bool(meta.get("bypass_min_gap")),
            )
        return None


def _kick_worker(*, immediate: bool = False) -> None:
    global _worker_running
    with _queue_lock:
        if _worker_running:
            return
        if not _pending_heap:
            return
        _worker_running = True
    threading.Thread(
        target=_worker_loop,
        kwargs={"immediate": immediate},
        daemon=True,
        name="scheduled-scan-worker",
    ).start()


def _worker_loop(*, immediate: bool = False) -> None:
    global _worker_running
    try:
        first = immediate
        while True:
            # Collect every scan that fired on this minute, then start them in
            # priority order without waiting for one to finish.
            # A manual run skips the first wait so its row exists before the UI polls.
            if first:
                first = False
            else:
                time.sleep(_COALESCE_SEC)
            batch: list[tuple[int, bool, bool]] = []
            while True:
                item = _dequeue_next()
                if item is None:
                    break
                batch.append(item)
            for index, (scheduled_id, force, bypass_min_gap) in enumerate(batch):
                if index:
                    time.sleep(_START_GAP_SEC)
                threading.Thread(
                    target=_execute_scheduled_scan,
                    args=(scheduled_id,),
                    kwargs={
                        "force": force,
                        "bypass_min_gap": bypass_min_gap,
                    },
                    daemon=True,
                    name=f"scheduled-scan-run-{scheduled_id}",
                ).start()
            with _queue_lock:
                if _pending_heap:
                    continue
                _worker_running = False
                return
    except Exception:
        logger.exception("Scheduled scan worker failed")
        with _queue_lock:
            _worker_running = False


def _drop_pending(scheduled_id: int) -> None:
    """Forget a heap entry so a manual run is not started a second time."""
    with _queue_lock:
        _pending_meta.pop(scheduled_id, None)


def _start_now(scheduled_id: int, *, bypass_min_gap: bool = False) -> None:
    """Manual run: start immediately, without the same-minute start queue."""
    db = SessionLocal()
    try:
        sched = db.query(ScheduledScan).filter(ScheduledScan.id == scheduled_id).first()
        name = (sched.name if sched else "") or f"#{scheduled_id}"
    finally:
        db.close()
    _drop_pending(scheduled_id)
    try:
        from app.services.scan_jobs import begin_schedule_progress

        begin_schedule_progress(scheduled_id, name=name, queued=False)
    except Exception:
        pass
    threading.Thread(
        target=_execute_scheduled_scan,
        args=(scheduled_id,),
        kwargs={"force": True, "bypass_min_gap": bypass_min_gap},
        daemon=True,
        name=f"scheduled-scan-now-{scheduled_id}",
    ).start()


def run_scheduled_scan(
    scheduled_id: int,
    *,
    force: bool = False,
    bypass_min_gap: bool = False,
) -> None:
    """Start a scan. Manual runs begin at once.

    Same-minute cron jobs still start together, VIOP then BIST then Nasdaq,
    without waiting for each other to finish.
    """
    if force:
        _start_now(scheduled_id, bypass_min_gap=bypass_min_gap)
        return
    _enqueue_scheduled_scan(
        scheduled_id,
        force=False,
        bypass_min_gap=bypass_min_gap,
    )
    _kick_worker()


def _track_viop_signals(
    sched,
    config: dict,
    results: list[dict],
    *,
    universe: str,
    timeframe: str,
    status: str = "open",
) -> None:
    """Add VIOP signals to Performans VIOP (Telegram başarısız olsa da yazılır)."""
    try:
        from app.services.viop_perf import level_mode_from_config, record_viop_signals

        record_viop_signals(
            scheduled_scan_id=int(sched.id),
            user_id=int(sched.user_id),
            source_label=str(sched.name or ""),
            timeframe=timeframe,
            universe=universe,
            custom_source_universe=config.get("custom_source_universe"),
            results=results,
            success_pct=config.get("success_pct"),
            level_mode=level_mode_from_config(config),
            status=status,
        )
    except Exception:
        logger.exception("VIOP performans kaydı atlandı (schedule %s)", getattr(sched, "id", None))


def _save_bar_marks(db: Session, scheduled_id: int, marks: dict[str, str]) -> None:
    """Remember the last closed bar per symbol so the next run can catch up."""
    now = _utc_now_naive()
    for symbol, last_bar in marks.items():
        db.merge(
            AlarmBarMark(
                scheduled_scan_id=scheduled_id,
                symbol=str(symbol)[:32],
                last_bar=str(last_bar)[:40],
                updated_at=now,
            )
        )


def _execute_scheduled_scan(
    scheduled_id: int,
    *,
    force: bool = False,
    bypass_min_gap: bool = False,
) -> None:
    """Run one scheduled scan. Other schedules may run at the same time."""
    db = SessionLocal()
    run_row: ScanRun | None = None
    try:
        db.execute(text("BEGIN IMMEDIATE"))
        sched = db.query(ScheduledScan).filter(ScheduledScan.id == scheduled_id).first()
        if not sched or (not sched.enabled and not force):
            db.rollback()
            try:
                from app.services.scan_jobs import clear_schedule_progress

                clear_schedule_progress(scheduled_id)
            except Exception:
                pass
            return

        skip = _duplicate_skip_reason(
            db,
            sched,
            force=force,
            bypass_min_gap=bypass_min_gap,
        )
        if skip:
            logger.info("Skipping scheduled scan %s (%s)", scheduled_id, skip)
            db.rollback()
            try:
                from app.services.scan_jobs import clear_schedule_progress

                clear_schedule_progress(scheduled_id)
            except Exception:
                pass
            return

        # Register live progress before the DB 'running' row so Özet never shows
        # a ghost "sürüyor" without percent/phase after refresh.
        from app.services.scan_jobs import (
            begin_schedule_progress,
            finish_schedule_progress,
            make_schedule_progress_callback,
            update_schedule_progress,
        )

        begin_schedule_progress(
            scheduled_id,
            name=sched.name or f"#{scheduled_id}",
            queued=False,
        )

        run_row = ScanRun(
            scheduled_scan_id=sched.id,
            started_at=_utc_now_naive(),
            status="running",
        )
        db.add(run_row)
        db.commit()
        db.refresh(run_row)
        update_schedule_progress(scheduled_id, run_id=run_row.id, status="running")
        progress = make_schedule_progress_callback(scheduled_id)

        config = json.loads(sched.config_json)
        alarm_success = {
            "include_success_pct": True,
            "success_pct": config.get("success_pct"),
            "trade_count": config.get("trade_count"),
            "rr": config.get("rr"),
        } if is_alarm_config(config) else {}
        from app.services.signal_dedupe import _direction, _price_key

        repeat_rows = (
            db.query(ScanSignalLast)
            .filter(
                ScanSignalLast.user_id == sched.user_id,
                ScanSignalLast.fingerprint == f"s:{int(sched.id)}",
            )
            .all()
        )
        repeat_prices = {
            (str(row.symbol).upper(), str(row.direction or "AL")): round(float(row.price), 2)
            for row in repeat_rows
        }
        streamed: set[tuple[str, str, float]] = set()  # handled keys (VIOP written / TG attempted)
        early_tg_sent = 0

        def _viop_conflict(item: dict, direction: str) -> str:
            """``ok``/``flip`` may be sent. ``same``/``blocked`` must not."""
            from app.services.telegram_service import _is_viop_scan
            from app.services.viop_perf import reverse_exit_enabled, viop_signal_conflict

            universe = str(config.get("universe") or "")
            custom = config.get("custom_source_universe")
            if not _is_viop_scan(universe, custom, [item]):
                return "ok"
            return viop_signal_conflict(
                str(item.get("symbol") or ""),
                direction,
                reverse_exit=reverse_exit_enabled(config),
            )

        def _telegram_ready() -> bool:
            return bool(
                telegram_configured()
                or (getattr(sched, "telegram_to", None) or "").strip()
                or (getattr(sched, "telegram_bot_token", None) or "").strip()
            )

        early_tg_errors: list[str] = []

        def _send_notice(item: dict, direction: str, conflict: str) -> bool:
            """Skip-notice: always store as notification; return True if TG delivered."""
            from app.services.telegram_service import send_telegram_viop_notice

            sent = False
            try:
                sent = bool(
                    send_telegram_viop_notice(
                        symbol=str(item.get("symbol") or ""),
                        price=float(item.get("price") or 0),
                        direction=direction,
                        reason=conflict,
                        timeframe=str(config.get("timeframe") or ""),
                        scan_name=sched.name,
                        signals=item.get("signals") if isinstance(item.get("signals"), dict) else None,
                        extra_chat_ids=getattr(sched, "telegram_to", None),
                        bot_token=getattr(sched, "telegram_bot_token", None),
                    )
                )
            except Exception as exc:
                logger.exception("VIOP bildirim gönderilemedi: %s %s", item.get("symbol"), direction)
                early_tg_errors.append(f"telegram bildirim ({conflict}): {exc}")
            if not sent:
                early_tg_errors.append(f"telegram bildirim ({conflict}): mesaj üretilmedi")
            # TG gitmese de istatistik/değerlendirme bozulmasın.
            _track_viop_signals(
                sched,
                config,
                [item],
                universe=str(config.get("universe") or ""),
                timeframe=str(config.get("timeframe") or ""),
                status="notification",
            )
            return sent

        def _on_match(row) -> None:
            nonlocal early_tg_sent
            item = {"symbol": row.symbol, "price": row.price, "signals": row.signals}
            symbol = str(row.symbol or "").strip().upper()
            price = _price_key(row.price)
            if not symbol or price is None:
                return
            direction = _direction(row.signals)
            if direction is None:
                return
            key = (symbol, direction, price)
            if key in streamed:
                return
            if repeat_prices.get((symbol, direction)) == price:
                return
            if not notify_telegram:
                return
            conflict = _viop_conflict(item, direction)
            if conflict in ("same", "blocked"):
                # Creds yoksa da VIOP notification kaydı düşsün.
                if _telegram_ready():
                    if _send_notice(item, direction, conflict):
                        early_tg_sent += 1
                else:
                    early_tg_errors.append("telegram: bot token / chat id yok (.env veya alarm)")
                    _track_viop_signals(
                        sched,
                        config,
                        [item],
                        universe=str(config.get("universe") or ""),
                        timeframe=str(config.get("timeframe") or ""),
                        status="notification",
                    )
                streamed.add(key)
                return
            if not _telegram_ready():
                early_tg_errors.append("telegram: bot token / chat id yok (.env veya alarm)")
                if conflict == "flip":
                    from app.services.viop_perf import close_open_as_reverse

                    close_open_as_reverse(symbol)
                _track_viop_signals(
                    sched,
                    config,
                    [item],
                    universe=str(config.get("universe") or ""),
                    timeframe=str(config.get("timeframe") or ""),
                )
                # streamed'e ekleme: batch TG tekrar dener; VIOP zaten yazıldı (dedupe).
                return
            tg_ok = False
            try:
                send_telegram_scan_result(
                    name=sched.name,
                    universe=str(config.get("universe") or ""),
                    timeframe=str(config.get("timeframe") or ""),
                    match_count=1,
                    tv_list_text="",
                    extra_chat_ids=getattr(sched, "telegram_to", None),
                    filename=f"tv_{sched.id}_live.txt",
                    results=[item],
                    custom_source_universe=config.get("custom_source_universe"),
                    bot_token=getattr(sched, "telegram_bot_token", None),
                    **alarm_success,
                )
                tg_ok = True
            except Exception as exc:
                logger.exception("Early telegram failed for %s", symbol)
                early_tg_errors.append(f"telegram: {exc}")
            # TG başarısız olsa da Performans VIOP'a yaz; batch tekrar TG dener.
            if conflict == "flip":
                from app.services.viop_perf import close_open_as_reverse

                close_open_as_reverse(symbol)
            _track_viop_signals(
                sched,
                config,
                [item],
                universe=str(config.get("universe") or ""),
                timeframe=str(config.get("timeframe") or ""),
            )
            if tg_ok:
                streamed.add(key)
                early_tg_sent += 1

        notify_telegram = bool(getattr(sched, "notify_telegram", True))
        # Alarms walk every closed bar since their last run, so a run that missed
        # a bar does not lose its signal. Plain schedules keep last-bar scoring.
        bar_marks_in: dict[str, str] | None = None
        bar_marks_out: dict[str, str] | None = None
        if is_alarm_config(config):
            bar_marks_in = {
                row.symbol: row.last_bar
                for row in db.query(AlarmBarMark)
                .filter(AlarmBarMark.scheduled_scan_id == sched.id)
                .all()
            }
            bar_marks_out = {}
        payload = execute_scan_config(
            config,
            db,
            progress_callback=progress,
            on_match=_on_match,
            bar_marks_in=bar_marks_in,
            bar_marks_out=bar_marks_out,
        )
        if bar_marks_out:
            _save_bar_marks(db, sched.id, bar_marks_out)
        from app.services.signal_dedupe import apply_repeat_price_filter, scan_fingerprint

        update_schedule_progress(
            scheduled_id,
            progress=92,
            phase="dedupe",
            message="Tekrarlar eleniyor…",
        )
        payload = apply_repeat_price_filter(
            db,
            payload,
            user_id=sched.user_id,
            fingerprint=scan_fingerprint(
                user_id=sched.user_id,
                scheduled_scan_id=sched.id,
            ),
        )

        tv_text = payload.get("tradingview_text") or ""
        match_count = int(payload.get("count") or 0)
        skipped_repeat = int(payload.get("skipped_repeat_price") or 0)
        email_sent = False
        notify_errors: list[str] = []

        update_schedule_progress(
            scheduled_id,
            progress=95,
            phase="notify",
            message="Bildirimler gönderiliyor…",
        )

        notify_email = bool(getattr(sched, "notify_email", True))
        send_email = notify_email and (sched.email_to or "").strip()
        email_skipped_repeat = False
        if send_email and match_count == 0 and skipped_repeat > 0:
            send_email = False
            email_skipped_repeat = True
            logger.info(
                "Scheduled scan %s: skipped email (%s same-price repeats, no new hits)",
                scheduled_id,
                skipped_repeat,
            )
        if send_email:
            try:
                subject = (
                    f"TradeLABtr tarama: {sched.name} — {match_count} eşleşme"
                )
                from app.services.telegram_service import format_signal_cards

                cards = format_signal_cards(
                    list(payload.get("results") or []),
                    universe=str(payload.get("universe") or ""),
                    timeframe=str(payload.get("timeframe") or ""),
                    custom_source_universe=payload.get("custom_source_universe"),
                    scan_name=sched.name,
                    **alarm_success,
                )
                body = f"Tarama: {sched.name}\nEşleşme: {match_count}\n"
                if alarm_success:
                    from app.services.alarm_service import (
                        format_rr_label,
                        format_success_pct_label,
                        format_trade_count_label,
                    )

                    body += f"Başarı: {format_success_pct_label(alarm_success.get('success_pct'))}\n"
                    body += f"İşlem: {format_trade_count_label(alarm_success.get('trade_count'))}\n"
                    body += f"R/R: {format_rr_label(alarm_success.get('rr'))}\n"
                if cards:
                    body += "\n" + "\n\n".join(cards) + "\n"
                body += "\nTradingView sembol listesi ekte (.txt).\n"
                if not tv_text.strip():
                    body += "\n(Bu turda eşleşme yok — ek boş liste.)\n"
                send_tv_list_email(
                    to_address=sched.email_to,
                    subject=subject,
                    body_text=body,
                    tv_list_text=tv_text or "# no matches\n",
                    filename=f"tv_{sched.id}_{run_row.id}.txt",
                )
                email_sent = True
            except Exception as exc:
                notify_errors.append(f"e-posta: {exc}")
                logger.exception("Email failed for schedule %s", scheduled_id)

        telegram_sent_count = int(early_tg_sent)
        telegram_sent = telegram_sent_count > 0
        notify_telegram = bool(getattr(sched, "notify_telegram", True))
        if early_tg_errors:
            notify_errors.extend(early_tg_errors)
        pending_results = []
        pending_notices: list[tuple[dict, str, str]] = []
        for item in list(payload.get("results") or []):
            symbol = str(item.get("symbol") or "").strip().upper()
            price = _price_key(item.get("price"))
            direction = _direction(item.get("signals"))
            if direction is None or price is None or (symbol, direction, price) in streamed:
                continue
            if repeat_prices.get((symbol, direction)) == price:
                continue
            conflict = _viop_conflict(item, direction)
            if conflict in ("same", "blocked"):
                pending_notices.append((item, direction, conflict))
                continue
            item["_viop_conflict"] = conflict
            pending_results.append(item)
        tg_creds_ok = (
            telegram_configured()
            or (getattr(sched, "telegram_to", None) or "").strip()
            or (getattr(sched, "telegram_bot_token", None) or "").strip()
        )

        def _commit_pending_viop(items: list[dict]) -> None:
            from app.services.viop_perf import close_open_as_reverse

            for item in items:
                if item.get("_viop_conflict") == "flip":
                    close_open_as_reverse(str(item.get("symbol") or ""))
            _track_viop_signals(
                sched,
                config,
                items,
                universe=str(payload.get("universe") or ""),
                timeframe=str(payload.get("timeframe") or ""),
            )

        if notify_telegram and pending_results and tg_creds_ok:
            try:
                sent = send_telegram_scan_result(
                    name=sched.name,
                    universe=str(payload.get("universe") or ""),
                    timeframe=str(payload.get("timeframe") or ""),
                    match_count=len(pending_results),
                    tv_list_text=tv_text or "",
                    extra_chat_ids=getattr(sched, "telegram_to", None),
                    filename=f"tv_{sched.id}_{run_row.id}.txt",
                    results=pending_results,
                    custom_source_universe=payload.get("custom_source_universe"),
                    bot_token=getattr(sched, "telegram_bot_token", None),
                    **alarm_success,
                )
                telegram_sent_count += int(sent or 0)
                telegram_sent = telegram_sent_count > 0
                if match_count > 0 and not telegram_sent and not pending_notices:
                    notify_errors.append(
                        "telegram: eşleşme vardı ama mesaj üretilmedi (token/chat id kaydı veya fiyat)"
                    )
            except Exception as exc:
                notify_errors.append(f"telegram: {exc}")
                logger.exception("Telegram failed for schedule %s", scheduled_id)
            # TG gitsin veya gitmesin: Performans VIOP istatistikleri bozulmasın.
            _commit_pending_viop(pending_results)
        elif notify_telegram and pending_results and not tg_creds_ok:
            notify_errors.append("telegram: bot token / chat id yok (.env veya alarm kaydı)")
            _commit_pending_viop(pending_results)

        if notify_telegram and pending_notices:
            for item, direction, conflict in pending_notices:
                symbol = str(item.get("symbol") or "").strip().upper()
                price = _price_key(item.get("price"))
                if price is None or (symbol, direction, price) in streamed:
                    continue
                if tg_creds_ok:
                    if _send_notice(item, direction, conflict):
                        telegram_sent_count += 1
                        telegram_sent = True
                else:
                    _track_viop_signals(
                        sched,
                        config,
                        [item],
                        universe=str(payload.get("universe") or ""),
                        timeframe=str(payload.get("timeframe") or ""),
                        status="notification",
                    )
                streamed.add((symbol, direction, price))

        notify_error = " | ".join(dict.fromkeys(notify_errors)) if notify_errors else None
        run_row.finished_at = _utc_now_naive()
        run_row.status = "success"
        run_row.match_count = match_count
        payload["email_sent"] = email_sent
        payload["email_skipped_repeat"] = email_skipped_repeat
        payload["telegram_sent"] = telegram_sent
        payload["telegram_sent_count"] = telegram_sent_count
        run_row.results_json = json.dumps(payload, ensure_ascii=False)
        run_row.tv_list_text = tv_text
        run_row.email_sent = email_sent
        run_row.error_message = notify_error

        sched.last_run_at = run_row.finished_at
        email_failed = (
            notify_email
            and bool((sched.email_to or "").strip())
            and not email_sent
            and not email_skipped_repeat
        )
        # Boş eşleşmede TG bilerek atlanır; hata sayma.
        telegram_failed = notify_telegram and match_count > 0 and not telegram_sent
        if notify_error and email_failed and telegram_failed:
            sched.last_status = "success_no_email"
        elif notify_error and email_failed:
            sched.last_status = "success_no_email"
        elif notify_error and telegram_failed:
            sched.last_status = "success_no_telegram"
        else:
            sched.last_status = "success"
        sched.last_match_count = match_count
        sched.last_error = notify_error
        db.commit()
        finish_schedule_progress(
            scheduled_id,
            ok=True,
            message=f"Tamamlandı — {match_count} eşleşme",
        )
        logger.info(
            "Scheduled scan %s done: %s matches, email=%s telegram=%s (%s msg)",
            scheduled_id,
            match_count,
            email_sent,
            telegram_sent,
            telegram_sent_count,
        )

        from app.services.track_service import ingest_scan_results

        ingest_scan_results(
            db,
            user_id=sched.user_id,
            payload=payload,
            source_type="scheduled",
            source_label=sched.name,
            scheduled_scan_id=sched.id,
            scan_run_id=run_row.id if run_row else None,
            schedule_type=sched.schedule_type,
        )
    except Exception as exc:
        logger.exception("Scheduled scan %s failed", scheduled_id)
        try:
            from app.services.scan_jobs import finish_schedule_progress

            finish_schedule_progress(scheduled_id, ok=False, message=str(exc)[:160])
        except Exception:
            pass
        if run_row:
            run_row.finished_at = _utc_now_naive()
            run_row.status = "error"
            run_row.error_message = str(exc)
            db.commit()
        sched = db.query(ScheduledScan).filter(ScheduledScan.id == scheduled_id).first()
        if sched:
            sched.last_run_at = _utc_now_naive()
            sched.last_status = "error"
            sched.last_error = str(exc)
            db.commit()
    finally:
        db.close()
