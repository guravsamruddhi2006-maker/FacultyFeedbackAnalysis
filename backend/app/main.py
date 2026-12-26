from __future__ import annotations

import logging
import time
from pathlib import Path
from uuid import uuid4

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app import __version__
from app.api import (
    admin,
    analytics,
    auth,
    catalog,
    cron,
    faculty,
    lifecycle,
    ml,
    password_reset,
    reports,
    students,
)
from app.core.config import Settings, settings
from app.db import connect


logger = logging.getLogger("facultyinsight")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
settings.validate()


frontend_dist_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _log_path(request: Request) -> str:
    """Log the matched route template, never an identifier embedded in the URL.

    Admin lifecycle and student routes include the USN in their concrete path.
    Logging the route template keeps request logs useful without retaining USNs,
    emails or other path parameters.
    """
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    return str(template) if template else "<unmatched>"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, *, production: bool):
        super().__init__(app)
        self.production = production

    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("x-request-id", str(uuid4()))
        started = time.perf_counter()
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        if self.production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        duration = (time.perf_counter() - started) * 1000
        logger.info(
            "%s %s %s %.1fms req=%s",
            request.method,
            _log_path(request),
            response.status_code,
            duration,
            request_id,
        )
        return response


def create_app(
    app_settings: Settings | None = None,
    *,
    frontend_dir: Path | None = None,
) -> FastAPI:
    """Build the FastAPI application for the given configuration.

    Kept as a factory so production-mode docs and header behaviour can be
    tested without reloading the module or mutating global settings.
    """
    cfg = app_settings or settings
    cfg.validate()
    docs_enabled = cfg.docs_enabled

    app = FastAPI(
        title=cfg.app_name,
        description=(
            "Intelligent faculty feedback analysis for a CSE department. "
            "Anonymous student feedback, strict faculty-level isolation, analytics and explainable NLP."
        ),
        version=__version__,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    app.add_middleware(
        SecurityHeadersMiddleware,
        production=cfg.app_env == "production",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["Content-Disposition", "X-Request-ID"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Please check the submitted values.",
                "errors": [
                    {"field": ".".join(str(part) for part in error.get("loc", [])[1:]), "message": error.get("msg")}
                    for error in exc.errors()
                ],
            },
        )

    @app.exception_handler(psycopg.OperationalError)
    async def database_unavailable_handler(request: Request, exc: psycopg.OperationalError):
        logger.exception("Database unavailable on %s", _log_path(request))
        return JSONResponse(
            status_code=503,
            content={"detail": "The database is temporarily unavailable. Please try again in a moment."},
        )

    @app.exception_handler(Exception)
    async def safe_error_handler(request: Request, exc: Exception):
        logger.exception("Unhandled error on %s", _log_path(request))
        return JSONResponse(status_code=500, content={"detail": "An unexpected error occurred. Please try again."})

    dist_dir = frontend_dist_dir if frontend_dir is None else frontend_dir
    if dist_dir.is_dir():
        # Production frontend build present (e.g., Vercel deployment): serve the SPA.
        app.frontend("/", directory=str(dist_dir), fallback="auto", check_dir=False)
    else:

        @app.get("/", tags=["Health"])
        def root():
            payload = {
                "name": cfg.app_name,
                "version": __version__,
            }
            if docs_enabled:
                payload["docs"] = "/docs"
            return payload

    @app.get("/health", tags=["Health"])
    def health():
        return {"status": "ok", "service": "facultyinsight-api", "version": __version__}

    @app.get("/health/db", tags=["Health"])
    def health_db():
        conn = connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                cur.fetchone()
        finally:
            conn.close()
        return {"status": "ok", "database": "connected"}

    for router in (
        auth.router,
        password_reset.router,
        catalog.router,
        admin.router,
        lifecycle.router,
        faculty.router,
        students.router,
        analytics.router,
        ml.router,
        reports.router,
        cron.router,
    ):
        app.include_router(router, prefix=cfg.api_prefix)

    return app


app = create_app()
