"""Usage and quota inspection endpoint under /api/v1 (API §7.8)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_caller_identity,
    get_client_ip_hash,
    get_db_session,
    get_settings,
)
from app.core.config import Settings
from app.schemas.usage import (
    QuotaBucketResponse,
    RepoQuotaResponse,
    UsageLimitsPayload,
    UsageResponse,
)
from app.services.auth.identity import CallerIdentity
from app.services.usage.service import get_usage_summary


def build_usage_router() -> APIRouter:
    """Create the /api/v1/usage router."""
    router = APIRouter(prefix="/api/v1", tags=["usage"])

    @router.get("/usage", response_model=UsageResponse)
    def read_usage(
        request: Request,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
        settings: Settings = Depends(get_settings),
    ) -> UsageResponse:
        client_ip_hash = get_client_ip_hash(request, settings=settings)
        summary = get_usage_summary(
            db,
            user_id=caller.user_id,
            client_ip_hash=client_ip_hash,
            max_questions_per_day=settings.max_questions_per_day,
            max_guides_per_day=settings.max_guides_per_day,
            max_anon_questions_per_ip_per_day=settings.max_anon_questions_per_ip_per_day,
            max_repos_per_user=settings.max_repos_per_user,
        )
        return UsageResponse(
            day=summary.day,
            resets_at=summary.resets_at,
            limits=UsageLimitsPayload(
                question=QuotaBucketResponse(
                    limit=summary.question.limit,
                    used=summary.question.used,
                    remaining=summary.question.remaining,
                ),
                guide=(
                    QuotaBucketResponse(
                        limit=summary.guide.limit,
                        used=summary.guide.used,
                        remaining=summary.guide.remaining,
                    )
                    if summary.guide is not None
                    else None
                ),
            ),
            repos=(
                RepoQuotaResponse(limit=summary.repos.limit, used=summary.repos.used)
                if summary.repos is not None
                else None
            ),
        )

    return router
