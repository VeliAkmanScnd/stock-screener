"""Performans VIOP: list, filter, export, refresh and delete tracked VIOP signals."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.api.auth_deps import get_current_user, get_current_user_light
from app.database import User, ViopSignal, get_db
from app.services.viop_overall import build_overall_report
from app.services.viop_perf import (
    OUTCOME_FILTERS,
    backfill_level_modes,
    backfill_missed_telegram_signals,
    reclassify_stacked_signals,
    filter_views,
    in_check_window,
    signal_view,
    summarize,
    update_open_signals,
)
from app.services.viop_perf_export import build_viop_perf_xlsx

router = APIRouter(prefix="/api/viop-perf", tags=["viop-perf"])


class _Filters:
    """Query parameters shared by the list and the Excel export."""

    def __init__(
        self,
        date_from: str | None = Query(None, description="Sinyal tarihi, en erken (YYYY-AA-GG)"),
        date_to: str | None = Query(None, description="Sinyal tarihi, en geç (YYYY-AA-GG)"),
        contract: str | None = Query(None, description="Kontrat içerir; virgülle birden çok"),
        direction: str | None = Query(None, description="AL veya SAT"),
        min_success: float | None = Query(None, ge=0, le=100),
        one_pct: str | None = Query(None, pattern="^(yes|no)$"),
        outcome: str | None = Query(None, description="good, mixed, bad, open veya notification"),
        level: str | None = Query(None, pattern="^(swing|pct)$"),
    ) -> None:
        if outcome and outcome not in OUTCOME_FILTERS:
            raise HTTPException(400, "Sonuç filtresi geçersiz.")
        for label, value in (("Başlangıç", date_from), ("Bitiş", date_to)):
            if value:
                try:
                    datetime.strptime(value, "%Y-%m-%d")
                except ValueError:
                    raise HTTPException(400, f"{label} tarihi geçersiz (YYYY-AA-GG).") from None
        self.kwargs = {
            "date_from": date_from,
            "date_to": date_to,
            "contract": contract,
            "direction": direction,
            "min_success": min_success,
            "one_pct": one_pct,
            "outcome": outcome,
            "level": level,
        }


def _all_views(db: Session, _user: User) -> list[dict]:
    """Every logged-in user sees the same signals as admin."""
    rows = (
        db.query(ViopSignal)
        .order_by(ViopSignal.signal_at.desc(), ViopSignal.id.desc())
        .all()
    )
    backfill_level_modes(rows, db)
    if reclassify_stacked_signals(db):
        db.expire_all()
        rows = (
            db.query(ViopSignal)
            .order_by(ViopSignal.signal_at.desc(), ViopSignal.id.desc())
            .all()
        )
    return [signal_view(r) for r in rows]


@router.get("")
def list_viop_signals(
    filters: _Filters = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    everything = _all_views(db, user)
    views = filter_views(everything, **filters.kwargs)
    return {
        "rows": views,
        "summary": summarize(views),
        "total_all": len(everything),
        "checking_now": in_check_window(),
    }


@router.get("/export.xlsx")
def export_viop_signals(
    filters: _Filters = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Excel of the rows the filters currently show."""
    views = filter_views(_all_views(db, user), **filters.kwargs)
    if not views:
        raise HTTPException(404, "İndirilecek sinyal yok.")
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    return Response(
        content=build_viop_perf_xlsx(views),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="performans-viop-{stamp}.xlsx"'},
    )


@router.get("/overall")
def overall_viop_performance(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Açık alarmlar + Performans VIOP TP/Stop sonuçları — Overall Performans raporu."""
    return build_overall_report(db, user_id=int(user.id))


@router.post("/refresh")
def refresh_viop_signals(
    force: bool = Query(True, description="Seans penceresini yok say (manuel tıklama)"),
    _user: User = Depends(get_current_user_light),
):
    """Açık sinyallerin fiyat / max değişim / TP-SL durumunu şimdi hesapla."""
    if not force and not in_check_window():
        raise HTTPException(
            status_code=409,
            detail="Seans dışı: kontrol yalnızca hafta içi 09:00–19:00 (İstanbul) arasında yapılır.",
        )
    return update_open_signals(force=True if force else False)


@router.post("/backfill-missed")
def backfill_missed_viop_signals(
    days: int = Query(45, ge=1, le=365),
    _user: User = Depends(get_current_user),
):
    """Özet’te TG’ye gitmeyen VIOP eşleşmelerini Performans VIOP tablosuna yazar."""
    stats = backfill_missed_telegram_signals(days=days)
    if stats.get("error"):
        raise HTTPException(500, stats["error"])
    try:
        stats["price_update"] = update_open_signals(force=True)
    except Exception as exc:
        stats["price_update_error"] = str(exc)
    return stats


@router.delete("/{signal_id}")
def delete_viop_signal(
    signal_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    row = db.query(ViopSignal).filter(ViopSignal.id == signal_id).first()
    if row is None or user.role != "admin":
        raise HTTPException(404, "Kayıt bulunamadı")
    db.delete(row)
    db.commit()
    return {"ok": True}
