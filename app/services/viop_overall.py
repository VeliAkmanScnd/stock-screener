"""Overall Performans: enabled alarms + live VIOP TP/Stop outcomes."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from app.database import ScheduledScan, ViopSignal
from app.services.alarm_service import (
    config_from_row,
    is_alarm_config,
    normalize_success_pct,
    normalize_trade_count,
    parse_contracts,
)
from app.services.ticker_format import to_viop_continuous_symbol


def _pay_from_contract(raw: str) -> str:
    cont = to_viop_continuous_symbol(str(raw or ""))
    if cont.endswith("1!"):
        return cont[:-2].upper()
    return re.sub(r"[^A-Z]", "", cont.upper())


def _win_rate(tp: int, sl: int) -> float | None:
    closed = tp + sl
    if closed <= 0:
        return None
    return round(100.0 * tp / closed, 2)


def build_overall_report(db: Session, *, user_id: int | None = None) -> dict[str, Any]:
    """Enabled alarms only; match VIOP signals by alarm id and/or pay."""
    q = db.query(ScheduledScan).order_by(ScheduledScan.name.asc(), ScheduledScan.id.asc())
    if user_id is not None:
        q = q.filter(ScheduledScan.user_id == int(user_id))
    alarms_raw = q.all()

    enabled: list[tuple[ScheduledScan, dict[str, Any], list[str], set[str]]] = []
    for row in alarms_raw:
        if not row.enabled:
            continue
        cfg = config_from_row(row)
        if not is_alarm_config(cfg):
            continue
        contracts = parse_contracts(cfg.get("custom_symbols") or "")
        pays = {_pay_from_contract(c) for c in contracts if _pay_from_contract(c)}
        enabled.append((row, cfg, contracts, pays))

    alarm_ids = {int(row.id) for row, _, _, _ in enabled}
    pays_all = {p for _, _, _, pays in enabled for p in pays}

    signals = (
        db.query(ViopSignal)
        .order_by(ViopSignal.signal_at.desc(), ViopSignal.id.desc())
        .all()
    )

    def _counts_for(rows: list[ViopSignal]) -> dict[str, int]:
        out = {"tp": 0, "sl": 0, "open": 0, "reverse": 0, "notification": 0, "expired": 0, "other": 0}
        for sig in rows:
            st = str(sig.status or "").strip().lower()
            if st in out:
                out[st] += 1
            else:
                out["other"] += 1
        return out

    # Prefer signals tied to this alarm; also include same-pay rows with no/foreign scan id
    # only when that pay belongs to exactly one enabled alarm (avoid double-count).
    pay_owner: dict[str, int | None] = {}
    for row, _, _, pays in enabled:
        for pay in pays:
            if pay in pay_owner and pay_owner[pay] != int(row.id):
                pay_owner[pay] = None  # shared / multi-alarm pay
            else:
                pay_owner.setdefault(pay, int(row.id))

    by_alarm: dict[int, list[ViopSignal]] = {int(row.id): [] for row, _, _, _ in enabled}
    seen_ids: set[int] = set()
    for sig in signals:
        sid = int(sig.id) if sig.id is not None else None
        scan_id = int(sig.scheduled_scan_id) if sig.scheduled_scan_id else None
        pay = _pay_from_contract(sig.symbol)
        if scan_id in by_alarm:
            if sid is not None:
                if sid in seen_ids:
                    continue
                seen_ids.add(sid)
            by_alarm[scan_id].append(sig)
            continue
        if pay in pays_all and pay_owner.get(pay) is not None:
            owner = pay_owner[pay]
            if owner is None:
                continue
            if sid is not None:
                if sid in seen_ids:
                    continue
                seen_ids.add(sid)
            by_alarm[owner].append(sig)

    rows_out: list[dict[str, Any]] = []
    tot = {"tp": 0, "sl": 0, "open": 0, "reverse": 0, "notification": 0, "expired": 0, "other": 0}
    baseline_weight = 0.0
    baseline_acc = 0.0

    for row, cfg, contracts, pays in enabled:
        cnt = _counts_for(by_alarm.get(int(row.id), []))
        for k in tot:
            tot[k] += cnt[k]
        baseline = normalize_success_pct(cfg.get("success_pct"))
        trades = normalize_trade_count(cfg.get("trade_count"))
        live = _win_rate(cnt["tp"], cnt["sl"])
        closed = cnt["tp"] + cnt["sl"]
        # Güncel: canlı TP/Stop varsa o; yoksa alarmın kayıtlı başarı oranı.
        current = live if live is not None else baseline
        if baseline is not None and trades:
            baseline_weight += float(trades)
            baseline_acc += float(baseline) * float(trades)
        elif baseline is not None:
            baseline_weight += 1.0
            baseline_acc += float(baseline)

        rows_out.append(
            {
                "alarm_id": int(row.id),
                "alarm_name": str(row.name or ""),
                "enabled": True,
                "pays": sorted(pays),
                "contracts": [to_viop_continuous_symbol(c) for c in contracts],
                "trade_count": trades,
                "baseline_success_pct": baseline,
                "tp": cnt["tp"],
                "sl": cnt["sl"],
                "open": cnt["open"],
                "reverse": cnt["reverse"],
                "notification": cnt["notification"],
                "expired": cnt["expired"],
                "closed": closed,
                "live_success_pct": live,
                "current_success_pct": current,
                "remaining_trades": (
                    max(0, int(trades) - closed) if trades is not None else None
                ),
            }
        )

    overall_live = _win_rate(tot["tp"], tot["sl"])
    overall_baseline = (
        round(baseline_acc / baseline_weight, 2) if baseline_weight > 0 else None
    )
    overall_current = overall_live if overall_live is not None else overall_baseline

    return {
        "alarms": rows_out,
        "alarm_count": len(rows_out),
        "totals": {
            **tot,
            "closed": tot["tp"] + tot["sl"],
            "signals": sum(tot.values()),
        },
        "overall": {
            "baseline_success_pct": overall_baseline,
            "live_success_pct": overall_live,
            "current_success_pct": overall_current,
            "tp": tot["tp"],
            "sl": tot["sl"],
            "open": tot["open"],
            "reverse": tot["reverse"],
            "notification": tot["notification"],
        },
        "pies": {
            "outcome": [
                {"key": "tp", "label": "TP", "value": tot["tp"], "color": "#2e7d32"},
                {"key": "sl", "label": "Stop", "value": tot["sl"], "color": "#c62828"},
                {"key": "open", "label": "Açık", "value": tot["open"], "color": "#546e7a"},
                {"key": "reverse", "label": "Reverse", "value": tot["reverse"], "color": "#6a1b9a"},
            ],
            "closed": [
                {"key": "tp", "label": "TP", "value": tot["tp"], "color": "#2e7d32"},
                {"key": "sl", "label": "Stop", "value": tot["sl"], "color": "#c62828"},
            ],
        },
    }
