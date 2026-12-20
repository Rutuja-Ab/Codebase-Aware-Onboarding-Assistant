"""FastAPI application factory, request context middleware, and error/router wiring."""

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from app.api.auth import build_auth_router
from app.api.conversations import build_conversations_router
from app.api.dependencies import SESSION_COOKIE_NAME
from app.api.guides import build_guides_router
from app.api.health import ReadinessChecker, build_health_router
from app.api.jobs import build_jobs_router
from app.api.repos import build_repos_router
from app.api.usage import build_usage_router
from app.core.config import AppEnv, Settings, load_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import (
    apply_security_headers,
    check_abuse_throttle,
    check_body_size_limit,
    check_csrf_headers,
    expand_local_dev_origins,
    normalize_origin,
)
from app.core.ratelimit import SlidingWindowRateLimiter
from app.core.request_context import reset_request_id, set_request_id
from app.core.security import hash_session_token
from app.db.readiness import check_database_readiness, verify_startup_embedding_dimension
from app.db.session import create_db_engine, create_session_factory, open_session_with_retry
from app.providers.embeddings.base import EmbeddingClient
from app.providers.github.base import GitHubClient
from app.providers.github.oauth import GitHubOAuthClient
from app.providers.llm.base import LLMClient
from app.repositories.sessions import get_session_by_token_hash
from app.services.answering.conversation_service import ConversationTurnTracker
from app.services.repos.maintenance import LazyCleanupCoordinator
from app.worker.__main__ import InProcessWorker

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
    oauth_client: GitHubOAuthClient | None = None,
    github_client: GitHubClient | None = None,
    embedding_client: EmbeddingClient | None = None,
    llm_client: LLMClient | None = None,
    rate_limiter: SlidingWindowRateLimiter | None = None,
    frontend_dist_dir: Path | None = None,
    enable_lazy_cleanup: bool | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application.

    Validates settings and embedding dimension compatibility at startup.
    """
    resolved_settings = settings or load_settings()
    configure_logging(resolved_settings.log_level)

    engine = create_db_engine(
        resolved_settings.database_url,
        pool_size=resolved_settings.db_pool_size,
        max_overflow=resolved_settings.db_max_overflow,
        ssl_require=resolved_settings.db_ssl_require,
    )
    verify_startup_embedding_dimension(engine, resolved_settings.embedding_dim)
    effective_readiness_check = readiness_check or (
        lambda: check_database_readiness(engine, resolved_settings.embedding_dim)
    )

    docs_url = "/docs" if resolved_settings.enable_api_docs else None
    redoc_url = "/redoc" if resolved_settings.enable_api_docs else None
    openapi_url = "/openapi.json" if resolved_settings.enable_api_docs else None

    cleanup_coordinator = LazyCleanupCoordinator()
    lazy_cleanup_enabled = (
        enable_lazy_cleanup
        if enable_lazy_cleanup is not None
        else resolved_settings.app_env != AppEnv.TEST
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        worker: InProcessWorker | None = None
        if resolved_settings.run_worker_in_process:
            worker = InProcessWorker(
                fastapi_app.state.session_factory,
                settings=resolved_settings,
                github=getattr(fastapi_app.state, "github_client", None),
                embedder=getattr(fastapi_app.state, "embedding_client", None),
                llm=getattr(fastapi_app.state, "llm_client", None),
                cleanup_coordinator=fastapi_app.state.cleanup_coordinator,
            )
            fastapi_app.state.in_process_worker = worker
            worker.start()
        try:
            yield
        finally:
            if worker is not None:
                worker.stop()
                fastapi_app.state.in_process_worker = None

    app = FastAPI(
        title="Codebase-Aware Onboarding Assistant",
        version="0.1.0",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.db_engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
    app.state.active_conversations = ConversationTurnTracker()
    app.state.cleanup_coordinator = cleanup_coordinator
    if oauth_client is not None:
        app.state.oauth_client = oauth_client
    if github_client is not None:
        app.state.github_client = github_client
    if embedding_client is not None:
        app.state.embedding_client = embedding_client
    if llm_client is not None:
        app.state.llm_client = llm_client

    allowed_origin = normalize_origin(resolved_settings.app_base_url)
    is_prod = resolved_settings.app_env == AppEnv.PROD
    allowed_origins = expand_local_dev_origins(allowed_origin, is_prod=is_prod)

    def _resolve_throttle_user_id(request: Request) -> str | None:
        raw_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if not raw_cookie or not raw_cookie.strip():
            return None
        with open_session_with_retry(app.state.session_factory) as db_sess:
            row = get_session_by_token_hash(db_sess, token_hash=hash_session_token(raw_cookie))
            return str(row.user_id) if row is not None and row.user_id is not None else None

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _resolve_request_id(request.headers.get("X-Request-ID"))
        request.state.request_id = request_id
        probe_ip = request.headers.get("X-Probe-Client-Ip")
        if probe_ip and request.url.path == "/api/v1/usage":
            xff_parts = [
                p.strip()
                for p in (request.headers.get("X-Forwarded-For") or "").split(",")
                if p.strip()
            ]
            hops_from_right = [
                len(xff_parts) - idx for idx, p in enumerate(xff_parts) if p == probe_ip.strip()
            ]
            logger.info(
                "Proxy hop probe count=%s right_offsets=%s cf=%s true_client=%s remote=%s proto=%s",
                len(xff_parts),
                hops_from_right,
                request.headers.get("CF-Connecting-IP") == probe_ip.strip(),
                request.headers.get("True-Client-IP") == probe_ip.strip(),
                (request.client.host if request.client is not None else None) == probe_ip.strip(),
                len(
                    [
                        p.strip()
                        for p in (request.headers.get("X-Forwarded-Proto") or "").split(",")
                        if p.strip()
                    ]
                ),
            )
        token = set_request_id(request_id)
        started = time.perf_counter()
        try:
            body_error = await check_body_size_limit(
                request,
                max_body_kb=resolved_settings.max_request_body_kb,
            )
            if body_error is not None:
                response = body_error
            else:
                throttle_error = check_abuse_throttle(
                    request,
                    limiter=app.state.rate_limiter,
                    settings=resolved_settings,
                    caller_user_id=_resolve_throttle_user_id(request),
                )
                if throttle_error is not None:
                    response = throttle_error
                else:
                    csrf_error = check_csrf_headers(request, allowed_origins=allowed_origins)
                    response = csrf_error if csrf_error is not None else await call_next(request)

            response.headers["X-Request-ID"] = request_id
            apply_security_headers(response, is_prod=is_prod, path=request.url.path)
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
            if (
                lazy_cleanup_enabled
                and resolved_settings.cleanup_interval_hours > 0
                and request.url.path not in ("/healthz", "/readyz")
            ):
                cleanup_coordinator.trigger_if_due_async(
                    app.state.session_factory,
                    interval_hours=resolved_settings.cleanup_interval_hours,
                )
            return response
        finally:
            reset_request_id(token)

    dist_dir = frontend_dist_dir or (Path(__file__).resolve().parents[2] / "frontend" / "dist")
    has_spa_dist = (dist_dir / "index.html").is_file()
    register_exception_handlers(app, spa_dist_dir=dist_dir if has_spa_dist else None)
    app.include_router(build_health_router(readiness_check=effective_readiness_check))
    app.include_router(build_auth_router())
    app.include_router(build_repos_router())
    app.include_router(build_conversations_router())
    app.include_router(build_guides_router())
    app.include_router(build_jobs_router())
    app.include_router(build_usage_router())

    if has_spa_dist:
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="spa-assets")

    return app
