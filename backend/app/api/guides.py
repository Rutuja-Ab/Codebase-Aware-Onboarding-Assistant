"""Onboarding guide HTTP endpoints under /api/v1 (API §4.5, §7.6)."""

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_caller_identity, get_db_session, get_settings
from app.core.config import Settings
from app.schemas.guides import CreateGuideResponse, GuideDetailResponse, GuideListResponse
from app.services.auth.identity import CallerIdentity
from app.services.guides.service import (
    build_guide_markdown_download,
    enqueue_guide_generation,
    get_guide_detail_for_owner,
    list_repo_guides,
)


def build_guides_router() -> APIRouter:
    """Create /api/v1/repos/{repo_id}/guides and /api/v1/guides/{guide_id}* endpoints."""
    router = APIRouter(prefix="/api/v1", tags=["guides"])

    @router.post(
        "/repos/{repo_id}/guides",
        response_model=CreateGuideResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def create_guide_endpoint(
        repo_id: uuid.UUID,
        response: Response,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
        settings: Settings = Depends(get_settings),
    ) -> CreateGuideResponse:
        created = enqueue_guide_generation(
            db,
            repo_id=repo_id,
            caller=caller,
            max_guides_per_day=settings.max_guides_per_day,
        )
        db.commit()
        response.headers["Location"] = f"/api/v1/jobs/{created.job.id}"
        return created

    @router.get("/repos/{repo_id}/guides", response_model=GuideListResponse)
    def list_guides_endpoint(
        repo_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> GuideListResponse:
        return list_repo_guides(db, repo_id=repo_id, caller=caller)

    @router.get("/guides/{guide_id}", response_model=GuideDetailResponse)
    def get_guide_endpoint(
        guide_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> GuideDetailResponse:
        return get_guide_detail_for_owner(db, guide_id=guide_id, caller=caller)

    @router.get("/guides/{guide_id}/download")
    def download_guide_endpoint(
        guide_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> Response:
        filename, markdown = build_guide_markdown_download(
            db,
            guide_id=guide_id,
            caller=caller,
        )
        return Response(
            content=markdown,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )

    return router
