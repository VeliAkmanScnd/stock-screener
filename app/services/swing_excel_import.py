"""Swing optimize Excel → alarm trade_count / success_pct import.

Reads highlighted (colored) parameter rows from VIOP Opt result workbooks and
writes ``islem`` → ``trade_count``, ``wr`` → ``success_pct`` (and ``rr`` when
present) onto matching single-contract alarms.

Skipped (left for manual entry):
- workbooks with more than one valid highlighted row
- pays that appear in more than one workbook
- pays that match more than one alarm
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import STORAGE_DIR
from app.database import ScheduledScan
from app.services.alarm_service import (
    build_scan_config,
    config_from_row,
    is_alarm_config,
    normalize_rr,
    normalize_success_pct,
    normalize_trade_count,
    parse_contracts,
)
from app.services.scan_executor import config_to_json
from app.services.scheduler import register_job, unregister_job
from app.services.ticker_format import to_viop_continuous_symbol

logger = logging.getLogger(__name__)

DEFAULT_SWING_EXCEL_DIR = STORAGE_DIR / "swing_opt_excels"
_SUFFIXES = ("_Lv1", "-100-2", "-100", "_100", "-2")


def swing_excel_dir(path: str | None = None) -> Path:
    raw = (path or "").strip()
    if raw:
        return Path(raw)
    import os

    env = (os.getenv("SWING_OPT_EXCEL_DIR") or "").strip()
    if env:
        return Path(env)
    return DEFAULT_SWING_EXCEL_DIR


def pay_from_stem(stem: str) -> str:
    name = str(stem or "").strip()
    if name.startswith("_"):
        name = name[1:]
    for suf in _SUFFIXES:
        if name.endswith(suf):
            name = name[: -len(suf)]
            break
    # trailing _Lv1 already handled; strip leftover junk like _P
    name = re.sub(r"[^A-Za-z]", "", name)
    return name.upper()


def _cell_rgb(cell) -> str | None:
    fill = cell.fill
    if not fill or fill.fill_type != "solid" or fill.fgColor is None:
        return None
    fg = fill.fgColor
    kind = getattr(fg, "type", None)
    if kind == "rgb" and fg.rgb:
        rgb = str(fg.rgb).upper()
        if rgb in ("00000000", "FFFFFFFF", "0", "FF000000"):
            return None
        return rgb
    if kind == "theme":
        return f"THEME:{fg.theme}"
    return None


def _is_data_row(ws, row: int) -> bool:
    wr = ws.cell(row, 19).value
    islem = ws.cell(row, 23).value
    cikis = ws.cell(row, 28).value
    try:
        float(wr)
        int(float(islem))
    except (TypeError, ValueError):
        return False
    return isinstance(cikis, str) and bool(cikis.strip())


def read_highlighted_rows(path: Path) -> list[dict[str, Any]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, data_only=False)
    ws = wb.active
    out: list[dict[str, Any]] = []
    for row in range(2, (ws.max_row or 0) + 1):
        if not _cell_rgb(ws.cell(row, 24)):
            continue
        if not _is_data_row(ws, row):
            continue
        wr = float(ws.cell(row, 19).value)
        islem = int(float(ws.cell(row, 23).value))
        rr_raw = ws.cell(row, 29).value
        out.append(
            {
                "row": row,
                "wr": wr,
                "islem": islem,
                "cikis": str(ws.cell(row, 28).value),
                "rr": normalize_rr(rr_raw),
                "symbol": ws.cell(row, 13).value or ws.cell(row, 1).value,
                "sira": ws.cell(row, 16).value,
            }
        )
    return out


def scan_swing_excels(folder: Path) -> dict[str, Any]:
    """Parse all xlsx in folder; classify single vs multi vs empty."""
    folder = Path(folder)
    singles: list[dict[str, Any]] = []
    multis: list[dict[str, Any]] = []
    empty: list[str] = []
    if not folder.is_dir():
        return {
            "folder": str(folder),
            "ok": False,
            "error": f"Klasör yok: {folder}",
            "singles": [],
            "multis": [],
            "empty": [],
        }
    for path in sorted(folder.glob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        try:
            rows = read_highlighted_rows(path)
        except Exception as exc:
            logger.exception("Swing excel okunamadı: %s", path)
            empty.append(f"{path.stem} (okuma hatası: {exc})")
            continue
        pay = pay_from_stem(path.stem)
        item = {
            "file": path.name,
            "stem": path.stem,
            "pay": pay,
            "rows": rows,
        }
        if not rows:
            empty.append(path.stem)
        elif len(rows) == 1:
            singles.append({**item, "pick": rows[0]})
        else:
            multis.append(item)
    return {
        "folder": str(folder),
        "ok": True,
        "singles": singles,
        "multis": multis,
        "empty": empty,
    }


def _alarm_pays(cfg: dict[str, Any]) -> set[str]:
    pays: set[str] = set()
    for raw in parse_contracts(cfg.get("custom_symbols") or ""):
        cont = to_viop_continuous_symbol(str(raw))
        if cont.endswith("1!"):
            pays.add(cont[:-2].upper())
        elif cont:
            pays.add(re.sub(r"[^A-Z]", "", cont.upper()))
    return pays


def _list_alarms(db: Session, user_id: int) -> list[tuple[ScheduledScan, dict[str, Any], set[str]]]:
    rows = (
        db.query(ScheduledScan)
        .filter(ScheduledScan.user_id == user_id)
        .order_by(ScheduledScan.id.asc())
        .all()
    )
    out = []
    for row in rows:
        cfg = config_from_row(row)
        if not is_alarm_config(cfg):
            continue
        out.append((row, cfg, _alarm_pays(cfg)))
    return out


def import_swing_excels_to_alarms(
    db: Session,
    *,
    user_id: int,
    folder: str | Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Apply single-highlight Excels onto uniquely matched alarms."""
    directory = swing_excel_dir(str(folder) if folder else None)
    scanned = scan_swing_excels(directory)
    if not scanned.get("ok"):
        return scanned

    # Same pay in multiple single files → manual
    by_pay: dict[str, list[dict[str, Any]]] = {}
    for item in scanned["singles"]:
        by_pay.setdefault(item["pay"], []).append(item)

    multi_file: list[dict[str, Any]] = []
    unique_singles: list[dict[str, Any]] = []
    for pay, items in sorted(by_pay.items()):
        if len(items) > 1:
            multi_file.append({"pay": pay, "files": items})
        else:
            unique_singles.append(items[0])

    alarms = _list_alarms(db, user_id)
    updated: list[dict[str, Any]] = []
    skipped_multi_alarm: list[dict[str, Any]] = []
    skipped_no_alarm: list[dict[str, Any]] = []

    for item in unique_singles:
        pay = item["pay"]
        pick = item["pick"]
        matches = [(row, cfg) for row, cfg, pays in alarms if pay in pays]
        if not matches:
            skipped_no_alarm.append(
                {
                    "pay": pay,
                    "file": item["file"],
                    "islem": pick["islem"],
                    "wr": pick["wr"],
                    "rr": pick["rr"],
                }
            )
            continue
        if len(matches) > 1:
            skipped_multi_alarm.append(
                {
                    "pay": pay,
                    "file": item["file"],
                    "islem": pick["islem"],
                    "wr": pick["wr"],
                    "rr": pick["rr"],
                    "alarms": [{"id": r.id, "name": r.name} for r, _ in matches],
                }
            )
            continue

        row, cfg = matches[0]
        trade_count = normalize_trade_count(pick["islem"])
        success_pct = normalize_success_pct(pick["wr"])
        rr = pick["rr"] if pick["rr"] is not None else cfg.get("rr")
        entry = {
            "pay": pay,
            "file": item["file"],
            "alarm_id": row.id,
            "alarm_name": row.name,
            "trade_count": trade_count,
            "success_pct": success_pct,
            "rr": normalize_rr(rr),
            "before": {
                "trade_count": normalize_trade_count(cfg.get("trade_count")),
                "success_pct": normalize_success_pct(cfg.get("success_pct")),
                "rr": normalize_rr(cfg.get("rr")),
            },
        }
        if dry_run:
            updated.append(entry)
            continue

        contracts = parse_contracts(cfg.get("custom_symbols") or "")
        pine_id = cfg.get("pine_script_id")
        if not pine_id or not contracts:
            skipped_no_alarm.append({**entry, "reason": "pine/kontrat eksik"})
            continue
        row.config_json = config_to_json(
            build_scan_config(
                pine_script_id=int(pine_id),
                pine_input_overrides=cfg.get("pine_input_overrides") or {},
                contracts=contracts,
                timeframe=str(cfg.get("timeframe") or row.schedule_type or "15m"),
                telegram_to=row.telegram_to,
                telegram_bot_token=row.telegram_bot_token,
                success_pct=success_pct,
                trade_count=trade_count,
                rr=rr,
            )
        )
        db.commit()
        db.refresh(row)
        unregister_job(row.id)
        if row.enabled:
            register_job(row)
        updated.append(entry)

    return {
        "folder": str(directory),
        "ok": True,
        "dry_run": dry_run,
        "updated": updated,
        "updated_count": len(updated),
        "manual_multi_color": [
            {
                "file": m["file"],
                "pay": m["pay"],
                "options": [
                    {
                        "row": r["row"],
                        "islem": r["islem"],
                        "wr": r["wr"],
                        "cikis": r["cikis"],
                        "rr": r["rr"],
                        "sira": r["sira"],
                    }
                    for r in m["rows"]
                ],
            }
            for m in scanned["multis"]
        ],
        "manual_multi_file": [
            {
                "pay": g["pay"],
                "options": [
                    {
                        "file": it["file"],
                        "islem": it["pick"]["islem"],
                        "wr": it["pick"]["wr"],
                        "cikis": it["pick"]["cikis"],
                        "rr": it["pick"]["rr"],
                    }
                    for it in g["files"]
                ],
            }
            for g in multi_file
        ],
        "manual_multi_alarm": skipped_multi_alarm,
        "manual_no_alarm": skipped_no_alarm,
        "manual_empty": scanned["empty"],
    }
