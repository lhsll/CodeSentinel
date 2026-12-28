"""FastAPI application factory."""

from __future__ import annotations

import logging
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from codesentinel import __version__
from codesentinel.api import (
    routes_audits,
    routes_findings,
    routes_projects,
    routes_repairs,
    routes_system,
    routes_ws,
)
from codesentinel.api.access import allowed
from codesentinel.core.config import Settings
from codesentinel.core.errors import CodeSentinelError, ConfigError
from codesentinel.core.logging import get_logger
from codesentinel.core.redaction import redact
from codesentinel.services.container import AppContainer, build_container

log = get_logger(__name__)


def _default_frontend_dir() -> Path | None:
    env = os.environ.get("CODESENTINEL_FRONTEND_DIR")
    candidates = [Path(env)] if env else []
    candidates.append(Path(__file__).parent.parent / "web")
    candidates.append(Path(__file__).resolve().parents[3] / "frontend" / "dist")
    for cand in candidates:
        if (cand / "index.html").is_file():
            return cand
    return None


def create_app(
    container: AppContainer | None = None,
    *,
    settings: Settings | None = None,
    frontend_dir: Path | None = None,
) -> FastAPI:
    resolved_settings = settings or (
        container.settings if container is not None else Settings.load()
    )
    resolved_settings.ensure_dirs()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if app.state.container is None:
            app.state.container = build_container(app.state.settings)
            app.state.owned = True
        try:
            yield
        finally:
            if app.state.owned and app.state.container is not None:
                import asyncio

                workers = list(app.state.container.background_tasks)
                for worker in workers:
                    worker.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
                app.state.container.close()
                app.state.container = None

    app = FastAPI(
        title="CodeSentinel API",
        description="Autonomous AI Code Auditor & Repair Engine — REST API",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/docs",
        redoc_url=None,
    )
    app.state.container = container
    app.state.owned = False
    app.state.settings = resolved_settings
    app.state.projects_root = (
        Path(os.environ.get("CODESENTINEL_PROJECTS_ROOT", ".")).expanduser().resolve()
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next: Any) -> Any:
        if not allowed(request):
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "origin_denied",
                        "message": "Use the loopback console directly",
                        "details": {},
                    }
                },
            )
        request_id = uuid.uuid4().hex[:12]
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = int((time.perf_counter() - started) * 1000)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        if not request.url.path.startswith("/docs"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
            )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Response-Time-ms"] = str(duration_ms)
        if request.url.path.startswith("/api/"):
            log.info(
                "%s %s -> %s (%d ms) [%s]",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
                request_id,
            )
        return response

    @app.exception_handler(CodeSentinelError)
    async def handle_domain_error(request: Request, exc: CodeSentinelError) -> JSONResponse:
        return JSONResponse(status_code=exc.http_status, content={"error": exc.to_dict()})

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [{"loc": e["loc"], "type": e["type"]} for e in exc.errors()[:20]]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "validation_error",
                    "message": "request validation failed",
                    "details": {"errors": errors},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": f"http_{exc.status_code}",
                    "message": str(exc.detail),
                    "details": {},
                }
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        log.error(
            "unhandled error on %s %s: %s",
            request.method,
            request.url.path,
            redact(f"{type(exc).__name__}: {exc}"),
        )
        logging.getLogger("codesentinel.api").debug("traceback", exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "internal_error",
                    "message": "internal server error",
                    "details": {},
                }
            },
        )

    app.include_router(routes_system.router)
    app.include_router(routes_projects.router)
    app.include_router(routes_audits.router)
    app.include_router(routes_findings.router)
    app.include_router(routes_repairs.repairs_router)
    app.include_router(routes_repairs.reports_router)
    app.include_router(routes_repairs.events_router)
    app.include_router(routes_ws.router)

    dist = frontend_dir if frontend_dir is not None else _default_frontend_dir()
    if dist is not None and (dist / "index.html").is_file():
        assets = dist / "assets"
        if assets.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets)), name="frontend-assets")

        @app.get("/{full_path:path}", include_in_schema=False, response_model=None)
        async def spa_fallback(full_path: str) -> Any:
            if full_path.startswith(("api/", "docs", "openapi")):
                return JSONResponse(
                    status_code=404,
                    content={
                        "error": {
                            "code": "not_found",
                            "message": "unknown API route",
                            "details": {},
                        }
                    },
                )
            candidate = (dist / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
                return FileResponse(str(candidate))
            return FileResponse(str(dist / "index.html"))

    return app


def run_server(
    settings: Settings | None = None, *, host: str | None = None, port: int | None = None
) -> None:
    import uvicorn

    settings = settings or Settings.load()
    if (host or settings.api_host) not in {"127.0.0.1", "localhost", "::1"}:
        raise ConfigError("serve is loopback only")
    app = create_app(settings=settings)
    uvicorn.run(
        app,
        host=host or settings.api_host,
        port=port or settings.api_port,
        log_level=settings.log_level.lower(),
        access_log=False,
        proxy_headers=False,
    )
