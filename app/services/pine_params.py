"""Merge Pine script input defaults with user overrides for scanning."""

from __future__ import annotations

import json
import re
from typing import Any

from app.services.pine_parser import PineInputParam, extract_pine_inputs

HIDDEN_PINE_GROUPS = {"Visual", "Display Settings"}
# Tester/backtest: ignore cosmetic + broker webhook fields.
TESTER_HIDDEN_PINE_GROUPS = HIDDEN_PINE_GROUPS | {"Webhook", "Visual"}
TESTER_HIDDEN_PINE_NAMES = {"lots", "oz_per_lot_in", "ic_symbol", "show_iu_cloud", "ColMode"}


def pine_inputs_for_tester(
    pine_code: str, saved_defaults: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Pine inputs exposed on the Market Bias / script tester grid."""
    rows = pine_inputs_for_api(pine_code, saved_defaults)
    out = []
    for row in rows:
        if row.get("group") in TESTER_HIDDEN_PINE_GROUPS:
            continue
        if row.get("name") in TESTER_HIDDEN_PINE_NAMES:
            continue
        if row.get("type") == "color":
            continue
        # Session windows (e.g. s1="0000-0800") get a dedicated start/end minute scanner.
        name = str(row.get("name") or "")
        val = str(row.get("value") if row.get("value") is not None else row.get("default") or "")
        if name in {"s1", "s2", "s3"} or (
            isinstance(val, str) and re.fullmatch(r"\d{4}-\d{4}", val.strip())
        ):
            row = dict(row)
            row["type"] = "session"
        out.append(row)
    return out


def _strip_quotes(val: str) -> str:
    v = val.strip()
    if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
        return v[1:-1]
    return v


def merge_pine_inputs(pine_code: str, overrides: dict[str, Any] | None = None) -> dict[str, str]:
    """Return input name -> string value (defaults + overrides)."""
    merged = {p.name: p.default for p in extract_pine_inputs(pine_code)}
    if not overrides:
        return merged
    known = set(merged)
    for key, raw in overrides.items():
        if key not in known and key not in ("scan_side", "sinyal"):
            continue
        if raw is None:
            continue
        if isinstance(raw, bool):
            merged[key] = "true" if raw else "false"
        else:
            merged[key] = str(raw).strip()
    return merged


def parse_saved_input_defaults(raw: str | None) -> dict[str, Any]:
    if not raw or not str(raw).strip():
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def effective_param_value(p: PineInputParam, saved: dict[str, Any] | None) -> str | bool | float | int:
    if saved and p.name in saved:
        return saved[p.name]
    return _display_default(p)


def pine_inputs_for_api(
    pine_code: str, saved_defaults: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in extract_pine_inputs(pine_code):
        if p.kind == "color" or p.group in HIDDEN_PINE_GROUPS:
            continue
        d = param_to_api_dict(p)
        d["value"] = effective_param_value(p, saved_defaults)
        d["pine_default"] = d["default"]
        out.append(d)
    from app.services.pine_alma_iu import is_alma_iu_script
    from app.services.pine_bias_alma_guven import is_bias_alma_guven_script
    from app.services.pine_bias_ts import is_bias_ts_script
    from app.services.pine_market_bias import is_market_bias_script
    from app.services.pine_strong_fresh import is_strong_fresh_script

    if is_strong_fresh_script(pine_code):
        saved = saved_defaults or {}
        if not any(p["name"] == "sinyal" for p in out):
            event = str(saved.get("sinyal") or "ikisi").strip().lower()
            out.insert(
                0,
                {
                    "name": "sinyal",
                    "type": "string",
                    "default": "ikisi",
                    "value": event or "ikisi",
                    "pine_default": "ikisi",
                    "label": "Olay",
                    "group": "Tarama",
                    "options": ["kirilim", "tasima", "ikisi"],
                },
            )
        if not any(p["name"] == "scan_side" for p in out):
            side = str(saved.get("scan_side") or "both").strip().lower()
            out.insert(
                1,
                {
                    "name": "scan_side",
                    "type": "string",
                    "default": "both",
                    "value": side or "both",
                    "pine_default": "both",
                    "label": "Yön (buy yukarı, sell aşağı)",
                    "group": "Tarama",
                    "options": ["both", "buy", "sell"],
                },
            )

    if (
        (
            is_alma_iu_script(pine_code)
            or is_bias_alma_guven_script(pine_code)
            or is_bias_ts_script(pine_code)
            or is_market_bias_script(pine_code)
        )
        and not any(p["name"] == "scan_side" for p in out)
    ):
        saved = (saved_defaults or {}).get("scan_side") or "both"
        out.insert(
            0,
            {
                "name": "scan_side",
                "type": "string",
                "default": "both",
                "value": str(saved).strip().lower() if saved else "both",
                "pine_default": "both",
                "label": "Tarama yönü",
                "group": "Sinyal filtreleri",
                "options": ["buy", "sell", "both"],
            },
        )
    return out


def param_to_api_dict(p: PineInputParam) -> dict[str, Any]:
    d: dict[str, Any] = {
        "name": p.name,
        "type": p.kind,
        "default": _display_default(p),
        "label": p.label,
        "group": p.group,
    }
    if p.options:
        d["options"] = p.options
    elif p.kind == "timeframe":
        d["type"] = "string"
        d["options"] = ["", "3", "5", "15", "30", "45", "60", "120", "240", "D"]
    if p.minval is not None:
        d["min"] = p.minval
    if p.maxval is not None:
        d["max"] = p.maxval
    if p.step is not None:
        d["step"] = p.step
    return d


def _display_default(p: PineInputParam) -> str | bool | float | int:
    if p.kind == "bool":
        return _parse_bool(p.default, False)
    if p.kind == "int":
        try:
            return int(float(_strip_quotes(p.default)))
        except ValueError:
            return p.default
    if p.kind == "float":
        try:
            return float(_strip_quotes(p.default))
        except ValueError:
            return p.default
    return _strip_quotes(p.default)


def _parse_bool(val: str, default: bool) -> bool:
    v = _strip_quotes(str(val)).lower()
    if v in ("true", "1", "yes"):
        return True
    if v in ("false", "0", "no"):
        return False
    return default


def applied_inputs_summary(pine_code: str, overrides: dict[str, Any] | None) -> list[dict[str, str]]:
    """Non-default values only, for scan result header."""
    if not overrides:
        return []
    merged = merge_pine_inputs(pine_code, overrides)
    defaults = {p.name: p.default for p in extract_pine_inputs(pine_code)}
    out: list[dict[str, str]] = []
    for p in extract_pine_inputs(pine_code):
        if p.group in HIDDEN_PINE_GROUPS:
            continue
        cur = merged.get(p.name, "")
        if str(cur).strip() != str(defaults.get(p.name, "")).strip():
            out.append({"name": p.name, "label": p.label, "value": str(cur)})
    return out
