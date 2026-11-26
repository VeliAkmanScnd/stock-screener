"""Performans VIOP: list, refresh and delete tracked VIOP signals."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.auth_deps import get_current_user, get_current_user_light
from app.database import User, ViopSignal, get_db
from app.services.viop_perf import (
    in_check_window,
    signal_view,
    summarize,
    update_open_signals,
)

router = APIRouter(prefix="/api/viop-perf", tags=["viop-perf"])


@router.get("")
def list_viop_signals(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(ViopSignal)
    if user.role != "admin":
        q = q.filter(ViopSignal.user_id == user.id)
    rows = q.order_by(ViopSignal.signal_at.desc(), ViopSignal.id.desc()).all()
    views = [signal_view(r) for r in rows]
    return {
        "rows": views,
        "summary": summarize(views),
        "checking_now": in_check_window(),
    }


@router.post("/refresh")
def refresh_viop_signals(_user: User = Depends(get_current_user_light)):
    """Re-check open signals now. Outside 09:00-19:00 Istanbul nothing is checked."""
    if not in_check_window():
        raise HTTPException(
            status_code=409,
            detail="Seans dışı: kontrol yalnızca hafta içi 09:00–19:00 (İstanbul) arasında yapılır.",
        )
    return update_open_signals()


@router.delete("/{signal_id}")
def delete_viop_signal(
    signal_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(ViopSignal).filter(ViopSignal.id == signal_id).first()
    if row is None or (user.role != "admin" and row.user_id != user.id):
        raise HTTPException(404, "Kayıt bulunamadı")
    db.delete(row)
    db.commit()
    return {"ok": True}
