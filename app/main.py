from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.api.admin_routes import router as admin_router
from app.api.auth_deps import optional_user
from app.api.auth_routes import router as auth_router
from app.api.calc_routes import router as calc_router
from app.api.schedule_routes import router as schedule_router
from app.api.help_routes import router as help_router
from app.api.dashboard_routes import router as dashboard_router
from app.api.alarm_routes import router as alarm_router
from app.api.optimize_routes import router as optimize_router
from app.api.track_routes import router as track_router
from app.api.viop_perf_routes import router as viop_perf_router
from app.api.routes import router
from app.config import BASE_DIR
from app.database import get_db
from app.services.calc_sidecar import start_calc_api, stop_calc_api
from app.services.scheduler import start_scheduler, stop_scheduler
from app.services.twelvedata_client import TwelveDataError


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        from app.services.pine_strong_fresh import ensure_strong_fresh_script

        ensure_strong_fresh_script()
    except Exception as exc:
        print(f"Strong Fresh script kaydedilemedi: {exc}", flush=True)
    try:
        from app.services.pine_alma_iu import (
            ensure_alma_iu_hisse_script,
            ensure_alma_iu_script,
        )

        ensure_alma_iu_script()
        ensure_alma_iu_hisse_script()
    except Exception as exc:
        print(f"ALMA_IU script kaydedilemedi: {exc}", flush=True)
    start_scheduler()
    try:
        from app.services.calc_screener import start_calc_screener

        start_calc_screener()
    except Exception as exc:
        print(f"Calc ranking baslatilamadi (tarama calisir): {exc}", flush=True)
    try:
        start_calc_api()
    except Exception as exc:
        print(f"Calc Node sidecar baslatilamadi: {exc}", flush=True)
    yield
    try:
        stop_calc_api()
    except Exception:
        pass
    stop_scheduler()


app = FastAPI(title="TradeLABtr Stock Screener", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def no_cache_ui(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in {"/", "/login"} or path.startswith("/calc"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(schedule_router)
app.include_router(dashboard_router)
app.include_router(track_router)
app.include_router(viop_perf_router)
app.include_router(alarm_router)
app.include_router(optimize_router)
app.include_router(help_router)
app.include_router(calc_router)
app.include_router(router)


@app.exception_handler(TwelveDataError)
async def twelve_data_error_handler(_request: Request, exc: TwelveDataError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_error_handler(_request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"detail": f"Sunucu hatası: {exc}"},
    )

static_dir = BASE_DIR / "static"
templates_dir = BASE_DIR / "templates"
calc_out = BASE_DIR / "calc" / "out"

app.mount("/static", StaticFiles(directory=static_dir), name="static")
if calc_out.is_dir():
    app.mount("/calc", StaticFiles(directory=calc_out, html=True), name="calc")
templates = Jinja2Templates(directory=templates_dir)


@app.get("/healthz")
async def healthz():
    from app.services.runtime_status import build_runtime_status

    return build_runtime_status()


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html")


@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(optional_user),
):
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse(request, "index.html")


@app.get("/optimize/review", response_class=HTMLResponse)
async def optimize_review_page(
    request: Request,
    user=Depends(optional_user),
):
    if user is None:
        return RedirectResponse(url="/login", status_code=302)
    return templates.TemplateResponse(request, "optimize_review.html")
