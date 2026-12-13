"""Pydantic schemas for onboarding guide endpoints (API §4.5, §5, §7.6)."""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.schemas.conversations import CitationSummary
from app.schemas.repos import JobSummary


class GuideSummary(BaseModel):
    """Public guide summary without body content (API §5)."""

    id: uuid.UUID
    repo_id: uuid.UUID
    version: int
    indexed_sha: str
    status: str
    created_at: datetime
    completed_at: datetime | None = None


class GuideListResponse(BaseModel):
    """Response body for GET /api/v1/repos/{repo_id}/guides (latest 3 complete versions)."""

    items: list[GuideSummary]


class GuideDetailResponse(GuideSummary):
    """Full guide payload returned by GET /api/v1/guides/{guide_id}."""

    content_md: str
    citations: list[CitationSummary]


class CreateGuideResponse(BaseModel):
    """202 response body for POST /api/v1/repos/{repo_id}/guides."""

    guide: GuideSummary
    job: JobSummary
