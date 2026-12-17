"""Сборка приложения: маршруты /api/* и (если есть) статический фронтенд из web/ на корневом адресе."""
from __future__ import annotations

from contextlib import asynccontextmanager

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from core.db import close_all_pools
from core.config import Settings, load_settings
from core.auth import AuthConfig, check_schema, connect_existing
from .deps import get_legacy_user
from .security import LoginLimiter, allowed_origin, allowed_transport

from .jobs import JobBusy
from .routers import archive, ask, auth, facts, model, profile, report, system
from .state import AppState

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    close_all_pools()

def create_app(settings: Settings | None = None, llm: Any = None) -> FastAPI:
    settings = settings or load_settings()
    expose_docs = settings.get("auth.expose_docs", True)
    app = FastAPI(title="DocAnalyzer AMR/RMS",
                  lifespan=lifespan,
                  docs_url="/api/docs" if expose_docs else None,
                  openapi_url="/api/openapi.json" if expose_docs else None,
                  redoc_url="/redoc" if expose_docs else None)
    app.state.auth_config = AuthConfig.from_settings(settings)
    app.state.auth_connect = lambda: connect_existing(settings)
    app.state.login_limiter = LoginLimiter()
    if app.state.auth_config.mode == "required":
        conn = app.state.auth_connect()
        try:
            check_schema(conn)
        finally:
            conn.close()
    app.state.core = AppState(settings, llm)

    @app.middleware("http")
    async def security(request: Request, call_next):
        is_api = request.url.path.startswith("/api/")
        if is_api and app.state.auth_config.mode == "required" and request.url.path != "/api/health":
            if not allowed_transport(request):
                return JSONResponse({"detail": "Требуется HTTPS (кроме localhost)"}, status_code=403,
                                    headers={"Cache-Control": "no-store"})
            if not allowed_origin(request):
                return JSONResponse({"detail": "Недопустимый источник запроса"}, status_code=403,
                                    headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        if is_api:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        if request.url.path.rstrip("/") == "/api/auth/login":
            # Не отражаем пароль из некорректного запроса в ответе FastAPI.
            return JSONResponse({"detail": "Некорректный логин или пароль"}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(JobBusy)
    async def _busy(_: Request, exc: JobBusy):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    app.include_router(system.public_router, prefix="/api")
    for module in (auth, profile):
        app.include_router(module.router, prefix="/api")
    for module in (system, archive, ask, facts, model, report):
        app.include_router(module.router, prefix="/api", dependencies=[Depends(get_legacy_user)])

    if (WEB_DIR / "index.html").exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app
