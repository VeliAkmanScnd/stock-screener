"""Market Bias optimizer API."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth_deps import get_current_user, get_current_user_light
from app.database import OptimizeHistory, OptimizePreset, User, get_db
from app.services.alarm_service import list_viop_pay_contracts
from app.services.fx_data import list_fx_tester_contracts
from app.services.borsapy_client import tradingview_auth_configured

router = APIRouter(prefix="/api/optimize", tags=["optimize"])


class OptimizeBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    market: str | None = None  # viop | fx | bist | nasdaq — required for US cash (else BIST assumed)
    timeframe: str = "15m"
    period: str = "60d"
    mode: str = "quick"
    side: str = "both"
    strategy: str = "bias"
    pine_script_id: int | None = None
    pine_input_overrides: dict[str, Any] | None = None
    min_win_rate: float = 40
    max_drawdown: float = 20
    min_profit_factor: float = 1.2
    min_profit: float = 5
    min_trades: int = Field(default=8, ge=1, le=500)
    max_combos: int = Field(default=50000, ge=20, le=50000)
    scan_all: bool = False
    ha_len: Any = None
    ha_len2: Any = None
    osc_len: Any = None
    ha_htf: Any = None
    exit_mode: Any = None
    rr_mult: Any = None
    swing_bars: Any = None
    tp_pct: Any = None
    sl_pct: Any = None
    reverse_exit: Any = None
    require_bar: Any = None
    max_same: Any = None
    med_mult: Any = None
    pine_param_grid: dict[str, Any] | None = None
    optimize: dict[str, bool] | None = None
    reference: dict[str, Any] | None = None


class ChartBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    market: str | None = None
    timeframe: str = "15m"
    period: str = "60d"
    job_id: str | None = None
    strategy: str = "bias"
    pine_script_id: int | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    start_equity: float = Field(default=10000, ge=100, le=10_000_000)


class PresetBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    symbol: str = ""
    config: dict[str, Any] = Field(default_factory=dict)


class ReviewSettingsBody(BaseModel):
    weekly_enabled: bool | None = None
    notify_email: bool | None = None
    email_to: str | None = None
    notify_telegram: bool | None = None
    telegram_to: str | None = None
    config: dict[str, Any] | None = None


def _preset_dict(row: OptimizePreset) -> dict[str, Any]:
    try:
        config = json.loads(row.config_json or "{}")
    except json.JSONDecodeError:
        config = {}
    return {
        "id": row.id,
        "name": row.name,
        "symbol": row.symbol or "",
        "config": config,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _owned_preset(db: Session, preset_id: int, user: User) -> OptimizePreset:
    q = db.query(OptimizePreset).filter(OptimizePreset.id == preset_id)
    if user.role != "admin":
        q = q.filter(OptimizePreset.user_id == user.id)
    row = q.first()
    if not row:
        raise HTTPException(404, "Kayıt bulunamadı")
    return row


@router.get("/contracts")
def optimize_contracts(_user: User = Depends(get_current_user_light)):
    from app.services.data_fetcher import get_bist_symbols, get_nasdaq_symbols
    from app.services.ticker_format import clean_bist_symbol, clean_us_symbol, us_tv_exchange

    viop = [{**row, "market": "viop", "tv_symbol": row.get("contract", "")} for row in list_viop_pay_contracts()]
    fx = list_fx_tester_contracts()
    bist = []
    for sym in get_bist_symbols():
        code = clean_bist_symbol(sym)
        if not code or code.endswith("1!"):
            continue
        bist.append(
            {
                "contract": code,
                "ticker": code,
                "name": code,
                "market": "bist",
                "tv_symbol": f"BIST:{code}",
            }
        )
    nasdaq = []
    for sym in get_nasdaq_symbols():
        code = clean_us_symbol(sym)
        if not code:
            continue
        nasdaq.append(
            {
                "contract": code,
                "ticker": code,
                "name": code,
                "market": "nasdaq",
                "tv_symbol": f"{us_tv_exchange(code, 'nasdaq')}:{code}",
            }
        )
    rows = viop + fx + bist + nasdaq
    return {
        "count": len(rows),
        "contracts": rows,
        "viop_count": len(viop),
        "fx_count": len(fx),
        "bist_count": len(bist),
        "nasdaq_count": len(nasdaq),
        "tv_auth": tradingview_auth_configured(),
        "fx_exchange": "ICMARKETS",
    }


@router.get("/strategies")
def optimize_strategies(_user: User = Depends(get_current_user_light)):
    from app.services.script_optimizer import list_tester_strategies

    rows = list_tester_strategies()
    return {"count": len(rows), "strategies": rows}


@router.get("/strategies/{script_id}/params")
def optimize_strategy_params(
    script_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user_light),
):
    """Pine inputs for the tester grid (ranges / toggles)."""
    from app.database import PineScript
    from app.services.pine_params import parse_saved_input_defaults, pine_inputs_for_tester
    from app.services.pine_storage import load_pine_content

    row = db.query(PineScript).filter(PineScript.id == int(script_id)).first()
    if not row:
        raise HTTPException(404, "Pine script bulunamadı")
    content = load_pine_content(row)
    saved = parse_saved_input_defaults(row.input_defaults)
    return {
        "id": row.id,
        "name": row.name,
        "al_source": row.al_source,
        "parameters": pine_inputs_for_tester(content, saved),
    }


class OptimizePlanBody(OptimizeBody):
    symbol: str = "PLAN"


@router.post("/plan")
def optimize_plan(body: OptimizePlanBody, _user: User = Depends(get_current_user_light)):
    from app.services.bias_optimizer import describe_search_plan

    return describe_search_plan(body.model_dump())


@router.post("/bias")
def start_bias_optimize(body: OptimizeBody, user: User = Depends(get_current_user_light)):
    from app.services.bias_optimizer import start_optimize_job
    from app.services.borsapy_client import is_borsapy_available

    if not is_borsapy_available():
        raise HTTPException(400, "borsapy yüklü değil")
    if not tradingview_auth_configured():
        raise HTTPException(400, "TradingView sessionid / sessionid_sign .env içinde yok")
    try:
        job_id = start_optimize_job(body.model_dump(), user_id=int(user.id))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"job_id": job_id, "status": "running"}


@router.get("/jobs/{job_id}")
def optimize_job(job_id: str, _user: User = Depends(get_current_user_light)):
    from app.services.bias_optimizer import get_optimize_job

    job = get_optimize_job(job_id)
    if not job:
        raise HTTPException(404, "Test bulunamadı veya süresi doldu")
    return job


@router.post("/chart")
def bias_chart(body: ChartBody, _user: User = Depends(get_current_user_light)):
    from app.services.script_optimizer import chart_selected_combo

    try:
        return chart_selected_combo(body.model_dump())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/jobs/{job_id}/stop")
def stop_bias_optimize(job_id: str, _user: User = Depends(get_current_user_light)):
    from app.services.bias_optimizer import cancel_optimize_job

    job = cancel_optimize_job(job_id)
    if not job:
        raise HTTPException(404, "Test bulunamadı veya süresi doldu")
    return job


@router.get("/presets")
def list_presets(
    symbol: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(OptimizePreset)
    if user.role != "admin":
        q = q.filter(OptimizePreset.user_id == user.id)
    want = (symbol or "").strip().upper()
    if want:
        q = q.filter((OptimizePreset.symbol == want) | (OptimizePreset.symbol == ""))
    rows = q.order_by(OptimizePreset.updated_at.desc()).all()
    return {"count": len(rows), "presets": [_preset_dict(r) for r in rows]}


@router.post("/presets")
def create_preset(
    body: PresetBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Kayıt adı gerekli")
    row = OptimizePreset(
        user_id=user.id,
        name=name,
        symbol=(body.symbol or "").strip().upper(),
        config_json=json.dumps(body.config or {}, ensure_ascii=False),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _preset_dict(row)


@router.put("/presets/{preset_id}")
def update_preset(
    preset_id: int,
    body: PresetBody,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = _owned_preset(db, preset_id, user)
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Kayıt adı gerekli")
    row.name = name
    row.symbol = (body.symbol or "").strip().upper()
    row.config_json = json.dumps(body.config or {}, ensure_ascii=False)
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return _preset_dict(row)


@router.delete("/presets/{preset_id}")
def delete_preset(
    preset_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = _owned_preset(db, preset_id, user)
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.get("/review")
def get_optimize_review(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from app.services.optimize_review import latest_run, review_settings, run_to_dict

    return {
        "settings": review_settings(db),
        "run": run_to_dict(latest_run(db)),
        "schedule": "Cuma 19:00 Europe/Istanbul",
    }


@router.put("/review/settings")
def put_optimize_review_settings(
    body: ReviewSettingsBody,
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    from app.services.optimize_review import save_review_settings

    try:
        return save_review_settings(
            db,
            weekly_enabled=body.weekly_enabled,
            notify_email=body.notify_email,
            email_to=body.email_to,
            notify_telegram=body.notify_telegram,
            telegram_to=body.telegram_to,
            config=body.config,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/review/start")
def start_optimize_review(body: ReviewSettingsBody | None = None, _user: User = Depends(get_current_user_light)):
    from app.services.borsapy_client import is_borsapy_available
    from app.services.optimize_review import start_review

    if not is_borsapy_available():
        raise HTTPException(400, "borsapy yüklü değil")
    if not tradingview_auth_configured():
        raise HTTPException(400, "TradingView sessionid / sessionid_sign .env içinde yok")
    try:
        return start_review((body.config if body else None) or None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/review/stop")
def stop_optimize_review(_user: User = Depends(get_current_user_light)):
    from app.services.optimize_review import cancel_review

    return cancel_review()


@router.post("/review/email")
def email_optimize_review(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    from app.services.optimize_review import latest_run, notify_review_finished, run_to_dict

    payload = run_to_dict(latest_run(db))
    if not payload or not payload.get("id"):
        raise HTTPException(404, "Gönderilecek rapor yok")
    if payload.get("status") in ("running", "cancelling"):
        raise HTTPException(409, "Tarama bitince gönderilir")
    try:
        result = notify_review_finished(payload["id"], force=True)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True, "run_id": payload["id"], **result}


def _history_summary(row: OptimizeHistory) -> dict[str, Any]:
    return {
        "id": row.id,
        "symbol": row.symbol or "",
        "timeframe": row.timeframe or "",
        "period": row.period or "",
        "tested": int(row.tested or 0),
        "passed": int(row.passed or 0),
        "saved_count": int(row.saved_count or 0),
        "best_wr": row.best_wr,
        "best_pf": row.best_pf,
        "best_profit": row.best_profit,
        "cancelled": bool(row.cancelled),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _owned_history(db: Session, history_id: int, user: User) -> OptimizeHistory:
    q = db.query(OptimizeHistory).filter(OptimizeHistory.id == history_id)
    if user.role != "admin":
        q = q.filter(OptimizeHistory.user_id == user.id)
    row = q.first()
    if not row:
        raise HTTPException(404, "Kayıtlı test bulunamadı")
    return row


@router.get("/history")
def list_optimize_history(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(OptimizeHistory)
    if user.role != "admin":
        q = q.filter(OptimizeHistory.user_id == user.id)
    rows = q.order_by(OptimizeHistory.created_at.desc(), OptimizeHistory.id.desc()).limit(100).all()
    return {"history": [_history_summary(r) for r in rows]}


@router.get("/history/{history_id}")
def get_optimize_history(
    history_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = _owned_history(db, history_id, user)
    try:
        payload = json.loads(row.payload_json or "{}")
    except json.JSONDecodeError:
        payload = {}
    return {"item": _history_summary(row), "payload": payload}


@router.delete("/history/{history_id}")
def delete_optimize_history(
    history_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = _owned_history(db, history_id, user)
    db.delete(row)
    db.commit()
    return {"ok": True}
