"""Expose only the AR operator interface; legacy authentication is not mounted."""
import os
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import runtime
from .identity import PRINCIPAL, authenticate, operator_user


def create_app(*, core_transport=None):
    from app.auth import get_current_user
    from app.database import check_runtime_database
    from app.main import app as core
    from app.registry import registry
    from app.settings import settings
    from .api import build_router
    from .administration import configuration_router

    settings.ensure_directories()
    check_runtime_database()
    registry.refresh()
    if registry.errors or not registry.get("ar-hexiao-daily-lab"):
        raise RuntimeError("BestFinance 极速版执行包校验失败。")
    core.dependency_overrides[get_current_user] = operator_user
    app = FastAPI(title="BestFinance 应收核销极速版", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def authenticate_request(request, call_next):
        if request.url.path == "/healthz":
            return await call_next(request)
        origin = request.headers.get("origin")
        if origin and origin not in os.environ.get("BESTFINANCE_TRUSTED_ORIGINS", "http://127.0.0.1:8000,http://localhost:8000").split(","):
            return JSONResponse(status_code=403, content={"detail":"不允许的页面来源。"})
        try:
            user = await run_in_threadpool(authenticate, request.headers.get("authorization", ""))
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
        token = PRINCIPAL.set(user)
        try:
            return await call_next(request)
        finally:
            PRINCIPAL.reset(token)

    @app.get("/healthz")
    def health():
        return {"status": "ok", "service": "bestfinance-ar-fast", "version": "0.1.0",
                "skill_version": registry.get("ar-hexiao-daily-lab").manifest.version,
                "skill_sha256": registry.get("ar-hexiao-daily-lab").skill_hash}

    app.include_router(build_router(settings.data_dir / "submissions", transport=core_transport or httpx.ASGITransport(app=core, raise_app_exceptions=False)),
                       prefix="/api/ar-fast")
    app.include_router(configuration_router(), prefix="/api/ar-fast")
    return app
