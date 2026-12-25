"""Unversioned liveness and readiness endpoints (API §4.7)."""

from collections.abc import Callable

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.errors import ErrorCode, ServiceUnavailableError

ReadinessChecker = Callable[[], bool]


class HealthResponse(BaseModel):
    """Minimal status payload with no internal details."""

    status: str


def build_health_router(readiness_check: ReadinessChecker | None = None) -> APIRouter:
    """Create the health router with an optional injectable readiness check."""
    router = APIRouter(tags=["health"])

    @router.get("/healthz", response_model=HealthResponse)
    async def healthz() -> HealthResponse:
        """Liveness check: confirms the API process is running."""
        return HealthResponse(status="ok")

    @router.head("/healthz", response_model=HealthResponse)
    async def healthz_head() -> HealthResponse:
        """Liveness HEAD check for uptime monitors without response body."""
        return await healthz()

    @router.get("/readyz", response_model=HealthResponse)
    async def readyz() -> HealthResponse:
        """Readiness check: confirms dependencies are ready without exposing internals."""
        is_ready = readiness_check() if readiness_check is not None else True
        if not is_ready:
            raise ServiceUnavailableError(
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="Not ready.",
            )
        return HealthResponse(status="ok")

    return router
