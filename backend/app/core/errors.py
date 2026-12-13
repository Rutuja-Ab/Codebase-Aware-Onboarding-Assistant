"""Typed domain errors, stable error codes (API §8.2), and single HTTP error mapper."""

import logging
from enum import StrEnum
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.request_context import get_request_id, reset_request_id, set_request_id
from app.schemas.errors import ErrorBody, ErrorEnvelope

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    """Canonical error codes from API §8.2."""

    INVALID_REQUEST = "invalid_request"
    UNAUTHENTICATED = "unauthenticated"
    CSRF_FAILED = "csrf_failed"
    NOT_FOUND = "not_found"
    REPO_NOT_READY = "repo_not_ready"
    REPO_REINDEX_REQUIRED = "repo_reindex_required"
    JOB_IN_PROGRESS = "job_in_progress"
    CONVERSATION_BUSY = "conversation_busy"
    REPO_ALREADY_ADDED = "repo_already_added"
    REPO_LIMIT_REACHED = "repo_limit_reached"
    JOB_NOT_RETRYABLE = "job_not_retryable"
    JOB_NOT_CANCELABLE = "job_not_cancelable"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    VALIDATION_ERROR = "validation_error"
    REPO_URL_INVALID = "repo_url_invalid"
    REPO_NOT_FOUND_ON_GITHUB = "repo_not_found_on_github"
    REPO_NOT_PUBLIC = "repo_not_public"
    REPO_TOO_LARGE = "repo_too_large"
    QUOTA_EXCEEDED = "quota_exceeded"
    REINDEX_COOLDOWN = "reindex_cooldown"
    RATE_LIMITED = "rate_limited"
    LLM_UNAVAILABLE = "llm_unavailable"
    EMBEDDING_UNAVAILABLE = "embedding_unavailable"
    GITHUB_UNAVAILABLE = "github_unavailable"
    SERVICE_UNAVAILABLE = "service_unavailable"
    GITHUB_RATE_LIMITED = "github_rate_limited"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    INTERNAL_ERROR = "internal_error"


class AppError(Exception):
    """Base domain error raised by services and mapped once at the API boundary."""

    def __init__(
        self,
        *,
        code: ErrorCode,
        http_status: int,
        message: str,
        details: dict[str, Any] | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.message = message
        self.details = details
        self.retry_after = retry_after


class InvalidRequestError(AppError):
    """Malformed request payload."""

    def __init__(self, message: str = "Malformed request.") -> None:
        super().__init__(
            code=ErrorCode.INVALID_REQUEST,
            http_status=status.HTTP_400_BAD_REQUEST,
            message=message,
        )


class UnauthenticatedError(AppError):
    """Missing or expired session on a protected endpoint."""

    def __init__(self, message: str = "Authentication required.") -> None:
        super().__init__(
            code=ErrorCode.UNAUTHENTICATED,
            http_status=status.HTTP_401_UNAUTHORIZED,
            message=message,
        )


class CsrfFailedError(AppError):
    """Missing CSRF header or mismatched Origin."""

    def __init__(self, message: str = "CSRF verification failed.") -> None:
        super().__init__(
            code=ErrorCode.CSRF_FAILED,
            http_status=status.HTTP_403_FORBIDDEN,
            message=message,
        )


class NotFoundError(AppError):
    """Resource missing or inaccessible to the caller (returns 404, never 403)."""

    def __init__(self, message: str = "Resource not found.") -> None:
        super().__init__(
            code=ErrorCode.NOT_FOUND,
            http_status=status.HTTP_404_NOT_FOUND,
            message=message,
        )


class ConflictError(AppError):
    """State conflict such as active job or repo limit reached."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            http_status=status.HTTP_409_CONFLICT,
            message=message,
            details=details,
        )


class PayloadTooLargeError(AppError):
    """Request body exceeded MAX_REQUEST_BODY_KB."""

    def __init__(self, message: str = "Request body too large.") -> None:
        super().__init__(
            code=ErrorCode.PAYLOAD_TOO_LARGE,
            http_status=status.HTTP_413_CONTENT_TOO_LARGE,
            message=message,
        )


class ValidationDomainError(AppError):
    """Domain validation error (422)."""

    def __init__(
        self,
        code: ErrorCode = ErrorCode.VALIDATION_ERROR,
        message: str = "Validation failed.",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            http_status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            message=message,
            details=details,
        )


class RateLimitExceededError(AppError):
    """Quota, cooldown, or abuse throttle limit reached (429)."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        retry_after: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            http_status=status.HTTP_429_TOO_MANY_REQUESTS,
            message=message,
            details=details,
            retry_after=retry_after,
        )


class ServiceUnavailableError(AppError):
    """Database down, service not ready, or GitHub rate limited (503)."""

    def __init__(
        self,
        code: ErrorCode = ErrorCode.SERVICE_UNAVAILABLE,
        message: str = "Service unavailable.",
        retry_after: int | None = None,
    ) -> None:
        super().__init__(
            code=code,
            http_status=status.HTTP_503_SERVICE_UNAVAILABLE,
            message=message,
            retry_after=retry_after,
        )


class UpstreamUnavailableError(AppError):
    """Upstream provider failed after retries (502)."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(
            code=code,
            http_status=status.HTTP_502_BAD_GATEWAY,
            message=message,
        )


class UpstreamTimeoutError(AppError):
    """Upstream provider exceeded its timeout (504)."""

    def __init__(self, message: str = "Upstream request timed out.") -> None:
        super().__init__(
            code=ErrorCode.UPSTREAM_TIMEOUT,
            http_status=status.HTTP_504_GATEWAY_TIMEOUT,
            message=message,
        )


def build_error_response(
    *,
    http_status: int,
    code: ErrorCode,
    message: str,
    details: dict[str, Any] | None = None,
    retry_after: int | None = None,
) -> JSONResponse:
    """Build the standardized JSON error envelope response with X-Request-ID and Retry-After."""
    request_id = get_request_id()
    envelope = ErrorEnvelope(
        error=ErrorBody(
            code=code.value,
            message=message,
            details=details,
            retry_after=retry_after,
            request_id=request_id,
        )
    )
    headers: dict[str, str] = {}
    if request_id:
        headers["X-Request-ID"] = request_id
    if retry_after is not None and http_status in (
        status.HTTP_429_TOO_MANY_REQUESTS,
        status.HTTP_503_SERVICE_UNAVAILABLE,
    ):
        headers["Retry-After"] = str(retry_after)

    return JSONResponse(
        status_code=http_status,
        content=envelope.model_dump(exclude_none=True),
        headers=headers,
    )


def register_exception_handlers(
    app: FastAPI,
    *,
    spa_dist_dir: Path | None = None,
) -> None:
    """Register the single global mapping from exceptions to the API error envelope."""
    resolved_spa_dist = spa_dist_dir.resolve() if spa_dist_dir is not None else None
    spa_index_html = (resolved_spa_dist / "index.html") if resolved_spa_dist is not None else None

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        logger.warning(
            "Domain error handled",
            extra={"error_code": exc.code.value, "status_code": exc.http_status},
        )
        return build_error_response(
            http_status=exc.http_status,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            retry_after=exc.retry_after,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Malformed JSON triggers a json_invalid error from FastAPI/Pydantic -> 400 invalid_request.
        raw_errors = exc.errors()
        if any(err.get("type") == "json_invalid" for err in raw_errors):
            return build_error_response(
                http_status=status.HTTP_400_BAD_REQUEST,
                code=ErrorCode.INVALID_REQUEST,
                message="Malformed JSON request body.",
            )

        fields = [
            {
                "field": ".".join(str(part) for part in err["loc"] if part != "body"),
                "reason": err["msg"],
            }
            for err in raw_errors
        ]
        return build_error_response(
            http_status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code=ErrorCode.VALIDATION_ERROR,
            message="Validation failed.",
            details={"fields": fields},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request, exc: StarletteHTTPException
    ) -> Response:
        if (
            exc.status_code == status.HTTP_404_NOT_FOUND
            and resolved_spa_dist is not None
            and spa_index_html is not None
            and spa_index_html.is_file()
            and request.method.upper() == "GET"
        ):
            req_path = request.url.path
            if (
                req_path != "/api"
                and not req_path.startswith("/api/")
                and req_path not in ("/healthz", "/readyz")
            ):
                rel = req_path.lstrip("/")
                if rel:
                    candidate = (resolved_spa_dist / rel).resolve()
                    if candidate.is_relative_to(resolved_spa_dist) and candidate.is_file():
                        return FileResponse(candidate)
                return FileResponse(spa_index_html)

        if exc.status_code == status.HTTP_404_NOT_FOUND:
            return build_error_response(
                http_status=status.HTTP_404_NOT_FOUND,
                code=ErrorCode.NOT_FOUND,
                message="Resource not found.",
            )
        return build_error_response(
            http_status=exc.status_code,
            code=ErrorCode.INVALID_REQUEST,
            message=str(exc.detail) if exc.detail else "Request failed.",
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        # ServerErrorMiddleware runs outside HTTP middleware, so re-bind request_id if unwound.
        token = None
        if not get_request_id():
            fallback_id = getattr(request.state, "request_id", "")
            if fallback_id:
                token = set_request_id(fallback_id)
        try:
            logger.exception(
                "Unhandled server error",
                extra={"error_code": ErrorCode.INTERNAL_ERROR.value},
                exc_info=exc,
            )
            return build_error_response(
                http_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                code=ErrorCode.INTERNAL_ERROR,
                message="An unexpected error occurred.",
            )
        finally:
            if token is not None:
                reset_request_id(token)
