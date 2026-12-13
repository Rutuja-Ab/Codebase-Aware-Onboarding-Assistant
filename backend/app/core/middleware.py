"""HTTP security middleware helpers: body-size limits, CSRF check, and security headers."""

from collections.abc import Set as AbstractSet
from urllib.parse import urlsplit

from fastapi import Request, Response, status

from app.core.config import Settings
from app.core.errors import ErrorCode, build_error_response
from app.core.ratelimit import (
    RateLimitBucket,
    SlidingWindowRateLimiter,
    classify_rate_limit_bucket,
)
from app.core.security import extract_client_ip, hash_client_ip

CSRF_HEADER_NAME = "X-Requested-By"
CSRF_HEADER_VALUE = "web-app"
_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def normalize_origin(url: str | None) -> str | None:
    """Extract lowercase scheme://netloc origin from a URL or Origin header."""
    if not url:
        return None
    parsed = urlsplit(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"


def expand_local_dev_origins(allowed_origin: str | None, *, is_prod: bool) -> frozenset[str]:
    """Allow matching localhost/127.0.0.1 loopback alias on the same scheme and port in non-prod."""
    if not allowed_origin:
        return frozenset()
    origins = {allowed_origin}
    if not is_prod:
        parsed = urlsplit(allowed_origin)
        port_suffix = f":{parsed.port}" if parsed.port is not None else ""
        if parsed.hostname == "localhost":
            origins.add(f"{parsed.scheme}://127.0.0.1{port_suffix}")
        elif parsed.hostname == "127.0.0.1":
            origins.add(f"{parsed.scheme}://localhost{port_suffix}")
    return frozenset(origins)


def check_csrf_headers(
    request: Request,
    *,
    allowed_origin: str | None = None,
    allowed_origins: AbstractSet[str] | None = None,
) -> Response | None:
    """Enforce custom X-Requested-By header and Origin match on state-changing requests."""
    if request.method.upper() not in _UNSAFE_METHODS:
        return None

    requested_by = request.headers.get(CSRF_HEADER_NAME)
    if requested_by != CSRF_HEADER_VALUE:
        return build_error_response(
            http_status=status.HTTP_403_FORBIDDEN,
            code=ErrorCode.CSRF_FAILED,
            message="CSRF verification failed.",
        )

    accepted = (
        allowed_origins
        if allowed_origins is not None
        else (frozenset({allowed_origin}) if allowed_origin else frozenset())
    )
    origin = normalize_origin(request.headers.get("Origin"))
    if not accepted or origin not in accepted:
        return build_error_response(
            http_status=status.HTTP_403_FORBIDDEN,
            code=ErrorCode.CSRF_FAILED,
            message="CSRF verification failed.",
        )

    return None


async def check_body_size_limit(request: Request, *, max_body_kb: int) -> Response | None:
    """Reject requests whose Content-Length or actual body exceeds max_body_kb (API §2)."""
    max_bytes = max_body_kb * 1024
    raw_content_length = request.headers.get("Content-Length")
    if raw_content_length is not None:
        try:
            content_length = int(raw_content_length)
        except ValueError:
            return build_error_response(
                http_status=status.HTTP_400_BAD_REQUEST,
                code=ErrorCode.INVALID_REQUEST,
                message="Invalid Content-Length header.",
            )
        if content_length > max_bytes:
            return build_error_response(
                http_status=status.HTTP_413_CONTENT_TOO_LARGE,
                code=ErrorCode.PAYLOAD_TOO_LARGE,
                message=f"Request body exceeds {max_body_kb} KB limit.",
            )

    if request.method.upper() in _UNSAFE_METHODS:
        body = await request.body()
        if len(body) > max_bytes:
            return build_error_response(
                http_status=status.HTTP_413_CONTENT_TOO_LARGE,
                code=ErrorCode.PAYLOAD_TOO_LARGE,
                message=f"Request body exceeds {max_body_kb} KB limit.",
            )
    return None


_API_CSP = "default-src 'none'; frame-ancestors 'none'"
_SPA_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https://avatars.githubusercontent.com; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def apply_security_headers(response: Response, *, is_prod: bool, path: str = "") -> None:
    """Attach baseline browser security headers (ARCHITECTURE §16)."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    csp = _API_CSP if (path.startswith("/api/") or path in ("/healthz", "/readyz")) else _SPA_CSP
    response.headers.setdefault("Content-Security-Policy", csp)
    if is_prod:
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )


def check_abuse_throttle(
    request: Request,
    *,
    limiter: SlidingWindowRateLimiter,
    settings: Settings,
    caller_user_id: str | None = None,
) -> Response | None:
    """Enforce per-minute auth/expensive/general abuse limits (API §2 step 2, §9.2)."""
    bucket = classify_rate_limit_bucket(request.method, request.url.path)
    if bucket is None:
        return None

    salt = settings.ip_hash_salt or settings.session_secret or "dev-ephemeral-ip-salt"
    remote_addr = request.client.host if request.client is not None else None
    client_ip = extract_client_ip(
        remote_addr=remote_addr,
        x_forwarded_for=request.headers.get("X-Forwarded-For"),
        trusted_proxy_hops=settings.trusted_proxy_hops,
    )
    ip_hash = hash_client_ip(client_ip=client_ip, salt=salt)

    if bucket == RateLimitBucket.AUTH:
        limit = settings.rate_limit_auth_per_min
        subject_key = f"ip:{ip_hash}"
    elif bucket == RateLimitBucket.EXPENSIVE:
        limit = settings.rate_limit_expensive_per_min
        subject_key = f"user:{caller_user_id}" if caller_user_id else f"ip:{ip_hash}"
    else:
        limit = settings.rate_limit_general_per_min
        subject_key = f"user:{caller_user_id}" if caller_user_id else f"ip:{ip_hash}"

    retry_after = limiter.check_and_record(
        bucket=bucket,
        subject_key=subject_key,
        limit=limit,
    )
    if retry_after is not None:
        return build_error_response(
            http_status=status.HTTP_429_TOO_MANY_REQUESTS,
            code=ErrorCode.RATE_LIMITED,
            message="Rate limit exceeded.",
            retry_after=retry_after,
        )
    return None
