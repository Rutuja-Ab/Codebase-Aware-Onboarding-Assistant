"""Pydantic schemas for authentication and caller identity endpoints (API §6.4)."""

import uuid

from pydantic import BaseModel


class UserSummary(BaseModel):
    """Public profile returned by GET /api/v1/me (never contains tokens or email)."""

    id: uuid.UUID
    github_id: int
    username: str
    avatar_url: str | None = None


class MeResponse(BaseModel):
    """Response envelope for GET /api/v1/me (user is null when signed out, API-1)."""

    user: UserSummary | None
