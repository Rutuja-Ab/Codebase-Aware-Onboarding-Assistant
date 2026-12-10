"""FastAPI application factory, request context middleware, and error/router wiring."""

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

from fastapi import FastAPI, Request, Response

from app.api.health import ReadinessChecker, build_health_router
from app.core.config import Settings, load_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.request_context import reset_request_id, set_request_id
from app.db.readiness import check_database_readiness, verify_startup_embedding_dimension
from app.db.session import create_db_engine, create_session_factory

logger = logging.getLogger(__name__)
_MAX_INCOMING_REQUEST_ID_LENGTH = 64


def _resolve_request_id(raw_header: str | None) -> str:
    if raw_header:
        cleaned = raw_header.strip()
        if cleaned and len(cleaned) <= _MAX_INCOMING_REQUEST_ID_LENGTH and cleaned.isascii():
            return cleaned
    return str(uuid.uuid4())


def create_app(
    settings: Settings | None = None,
    readiness_check: ReadinessChecker | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application.

    Validates settings and embedding dimension compatibility at startup.
    """
    resolved_settings = settings or load_settings(env_file=Path(".env"))
    configure_logging(resolved_settings.log_level)

    engine = create_db_engine(resolved_settings.database_url)
    verify_startup_embedding_dimension(engine, resolved_settings.embedding_dim)
    effective_readiness_check = readiness_check or (
        lambda: check_database_readiness(engine, resolved_settings.embedding_dim)
    )

    docs_url = "/docs" if resolved_settings.enable_api_docs else None
    redoc_url = "/redoc" if resolved_settings.enable_api_docs else None
    openapi_url = "/openapi.json" if resolved_settings.enable_api_docs else None

    app = FastAPI(
        title="Codebase-Aware Onboarding Assistant",
        version="0.1.0",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
    )
    app.state.settings = resolved_settings
    app.state.db_engine = engine
    app.state.session_factory = create_session_factory(engine)

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _resolve_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        token = set_request_id(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.info(
                "Request completed",
                extra={
                    "method": request.method,
                    "route": request.url.path,
                    "status_code": response.status_code,
                    "latency_ms": latency_ms,
                },
            )
            return response
        finally:
            reset_request_id(token)

    register_exception_handlers(app)
    app.include_router(build_health_router(readiness_check=effective_readiness_check))
    return app
