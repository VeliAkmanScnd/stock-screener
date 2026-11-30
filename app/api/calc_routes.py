"""Ranking JSON: prefer Node sidecar, always fall back to Python+yfinance."""

from __future__ import annotations

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.services.calc_screener import get_snapshot, start_calc_screener
from app.services.calc_sidecar import calc_api_base
from app.services.viop_lot_export import (
    DEFAULT_AMOUNT,
    MAX_AMOUNT,
    build_lot_xlsx,
    compute_lot_rows,
)
from app.services.viop_contracts import get_viop_contracts_payload, refresh_viop_contracts

router = APIRouter()


def _python_snapshot() -> dict:
    start_calc_screener()
    return get_snapshot()


@router.get("/api/screener")
async def screener_proxy(request: Request):
    target = f"{calc_api_base()}/api/screener"
    query = str(request.query_params)
    if query:
        target = f"{target}?{query}"
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            response = await client.get(target)
        if response.status_code == 200:
            payload = response.json()
            names = payload.get("names") or {}
            rows = payload.get("rows") or []
            if rows or names.get("nasdaq") or names.get("nyse"):
                return Response(
                    content=response.content,
                    status_code=200,
                    media_type="application/json",
                    headers={"Cache-Control": "no-store"},
                )
    except (httpx.RequestError, ValueError):
        pass
    snapshot = _python_snapshot()
    return JSONResponse(snapshot, headers={"Cache-Control": "no-store"})


@router.get("/api/viop-contracts")
def viop_contracts_snapshot():
    return JSONResponse(
        get_viop_contracts_payload(),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/viop-contracts/lots.xlsx")
def viop_contracts_lots_xlsx(amount: float = DEFAULT_AMOUNT, tickers: str = ""):
    """Excel of the "alınabilir lot" table; ``tickers`` keeps the on-screen rows/order."""
    if not (0 < amount <= MAX_AMOUNT):
        raise HTTPException(status_code=400, detail="Geçersiz tutar")
    payload = get_viop_contracts_payload()
    wanted = [t for t in tickers.split(",") if t.strip()] or None
    rows = compute_lot_rows(payload.get("contracts") or [], amount, wanted)
    if not rows:
        raise HTTPException(status_code=404, detail="Dışa aktarılacak sözleşme yok")
    label = f"{int(amount)}" if float(amount).is_integer() else f"{amount:.2f}"
    return Response(
        content=build_lot_xlsx(rows),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="viop-alinabilir-lot-{label}TL.xlsx"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/viop-contracts/refresh")
def viop_contracts_refresh():
    try:
        from app.services.data_fetcher import refresh_viop_scan_universe

        universe = refresh_viop_scan_universe(force=True)
        result = refresh_viop_contracts(force=True)
    except Exception as exc:
        return JSONResponse(
            {"ok": False, "detail": str(exc)},
            status_code=500,
            headers={"Cache-Control": "no-store"},
        )
    payload = get_viop_contracts_payload()
    return JSONResponse(
        {
            **result,
            "scan_universe": universe,
            "contracts": payload.get("contracts") or [],
        },
        headers={"Cache-Control": "no-store"},
    )
