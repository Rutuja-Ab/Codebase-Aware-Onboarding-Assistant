"""FastAPI dependencies for database sessions, caller identity, and auth helpers."""

from collections.abc import Generator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import AppEnv, Settings
from app.core.errors import ErrorCode, ServiceUnavailableError
from app.core.security import (
    TokenEncryptor,
    extract_client_ip,
    extract_request_scheme,
    hash_client_ip,
)
from app.db.session import open_session_with_retry
from app.providers.embeddings.base import EmbeddingClient
from app.providers.embeddings.gemini import GeminiEmbeddingClient
from app.providers.github.base import GitHubClient
from app.providers.github.http import HttpGitHubClient
from app.providers.github.oauth import GitHubOAuthClient, HttpGitHubOAuthClient
from app.providers.llm.base import LLMClient
from app.providers.llm.gemini import GeminiLLMClient
from app.services.answering.conversation_service import ConversationTurnTracker
from app.services.auth.identity import CallerIdentity
from app.services.auth.sessions import load_github_token, resolve_session

SESSION_COOKIE_NAME = "rag_session"
OAUTH_STATE_COOKIE_NAME = "oauth_state"


def get_settings(request: Request) -> Settings:
    """Return validated application Settings from app.state."""
    return request.app.state.settings  # type: ignore[no-any-return]


def get_db_session(request: Request) -> Generator[Session, None, None]:
    """Yield a SQLAlchemy Session per HTTP request, retrying once on dropped idle sockets."""
    session_factory = request.app.state.session_factory
    session = open_session_with_retry(session_factory)
    try:
        yield session
    finally:
        session.close()


def get_caller_identity(
    request: Request,
    db: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CallerIdentity:
    """Resolve the caller's session cookie (hash lookup + expiry/idle checks)."""
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    active = resolve_session(
        db,
        raw_token=raw_token,
        idle_hours=settings.session_idle_hours,
    )
    db.commit()
    if active is None:
        return CallerIdentity()
    return CallerIdentity(user_id=active.user_id, session_id=active.session_id)


def get_client_ip_hash(request: Request, *, settings: Settings) -> str:
    """Resolve client IP with trusted proxy hops and return its salted SHA-256 hash."""
    salt = (
        settings.ip_hash_salt
        or settings.session_secret
        or "dev-ephemeral-ip-salt"
    )
    remote_addr = request.client.host if request.client is not None else None
    client_ip = extract_client_ip(
        remote_addr=remote_addr,
        x_forwarded_for=request.headers.get("X-Forwarded-For"),
        trusted_proxy_hops=settings.trusted_proxy_hops,
    )
    return hash_client_ip(client_ip=client_ip, salt=salt)


def get_session_secret(settings: Settings) -> str:
    """Return configured SESSION_SECRET or raise 503 if auth is not configured."""
    if not settings.session_secret or not settings.session_secret.strip():
        raise ServiceUnavailableError(
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="Authentication session secret is not configured.",
        )
    return settings.session_secret


def get_token_encryptor(settings: Settings) -> TokenEncryptor:
    """Build TokenEncryptor from TOKEN_ENCRYPTION_KEY or raise 503 if missing."""
    if not settings.token_encryption_key or not settings.token_encryption_key.strip():
        raise ServiceUnavailableError(
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="Token encryption key is not configured.",
        )
    return TokenEncryptor(secret=settings.token_encryption_key)


def get_oauth_client(request: Request) -> GitHubOAuthClient:
    """Return injected OAuth client (in tests) or construct HttpGitHubOAuthClient."""
    injected: GitHubOAuthClient | None = getattr(request.app.state, "oauth_client", None)
    if injected is not None:
        return injected

    settings = get_settings(request)
    if (
        not settings.github_oauth_client_id
        or not settings.github_oauth_client_secret
        or not settings.github_oauth_redirect_url
    ):
        raise ServiceUnavailableError(
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="GitHub OAuth is not configured.",
        )
    return HttpGitHubOAuthClient(
        client_id=settings.github_oauth_client_id,
        client_secret=settings.github_oauth_client_secret,
        redirect_url=settings.github_oauth_redirect_url,
        api_version=settings.github_api_version,
    )


def get_github_client_for_caller(
    request: Request,
    *,
    caller: CallerIdentity,
    db: Session,
    settings: Settings,
) -> GitHubClient:
    """Return injected GitHubClient (tests) or HttpGitHubClient with caller's decrypted token."""
    injected: GitHubClient | None = getattr(request.app.state, "github_client", None)
    if injected is not None:
        return injected

    token = settings.github_server_token
    if caller.user_id is not None and settings.token_encryption_key:
        encryptor = TokenEncryptor(secret=settings.token_encryption_key)
        decrypted = load_github_token(db, user_id=caller.user_id, encryptor=encryptor)
        if decrypted:
            token = decrypted

    return HttpGitHubClient(
        token=token,
        api_version=settings.github_api_version,
    )


def cookie_secure_flag(settings: Settings, request: Request | None = None) -> bool:
    """Set Secure cookies in prod or when the trusted proxy reports HTTPS."""
    if settings.app_env == AppEnv.PROD:
        return True
    if request is None:
        return False
    scheme = extract_request_scheme(
        raw_scheme=request.url.scheme,
        x_forwarded_proto=request.headers.get("X-Forwarded-Proto"),
        trusted_proxy_hops=settings.trusted_proxy_hops,
    )
    return scheme == "https"


def get_embedding_client(request: Request) -> EmbeddingClient:
    """Return injected EmbeddingClient (tests) or configured GeminiEmbeddingClient."""
    injected: EmbeddingClient | None = getattr(request.app.state, "embedding_client", None)
    if injected is not None:
        return injected

    settings = get_settings(request)
    if not settings.embedding_api_key or not settings.embedding_api_key.strip():
        raise ServiceUnavailableError(
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="Embedding provider API key is not configured.",
        )
    return GeminiEmbeddingClient(
        api_key=settings.embedding_api_key,
        model=settings.embedding_model,
        dimension=settings.embedding_dim,
        batch_size=settings.embed_batch_size,
        max_retries=settings.embed_max_retries,
    )


def get_llm_client(request: Request) -> LLMClient:
    """Return injected LLMClient (tests) or configured GeminiLLMClient."""
    injected: LLMClient | None = getattr(request.app.state, "llm_client", None)
    if injected is not None:
        return injected

    settings = get_settings(request)
    if not settings.llm_api_key or not settings.llm_api_key.strip():
        raise ServiceUnavailableError(
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="LLM provider API key is not configured.",
        )
    if not settings.llm_model or not settings.llm_model.strip():
        raise ServiceUnavailableError(
            code=ErrorCode.SERVICE_UNAVAILABLE,
            message="LLM_MODEL is not configured.",
        )
    return GeminiLLMClient(
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        timeout_seconds=float(settings.llm_timeout_seconds),
        max_retries=settings.llm_max_retries,
        max_concurrency=settings.llm_max_concurrency,
    )


def get_conversation_tracker(request: Request) -> ConversationTurnTracker:
    """Return the process-wide in-flight conversation tracker."""
    return request.app.state.active_conversations  # type: ignore[no-any-return]


def wake_in_process_worker(request: Request) -> None:
    """Wake the optional in-process worker thread immediately after enqueueing a job."""
    worker = getattr(request.app.state, "in_process_worker", None)
    if worker is not None:
        wake_fn = getattr(worker, "wake", None)
        if callable(wake_fn):
            wake_fn()


SettingsDep = Annotated[Settings, Depends(get_settings)]
DbSessionDep = Annotated[Session, Depends(get_db_session)]
CallerIdentityDep = Annotated[CallerIdentity, Depends(get_caller_identity)]
OAuthClientDep = Annotated[GitHubOAuthClient, Depends(get_oauth_client)]
EmbeddingClientDep = Annotated[EmbeddingClient, Depends(get_embedding_client)]
LLMClientDep = Annotated[LLMClient, Depends(get_llm_client)]
ConversationTrackerDep = Annotated[ConversationTurnTracker, Depends(get_conversation_tracker)]
