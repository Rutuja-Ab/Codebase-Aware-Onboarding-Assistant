"""Pydantic response schemas for GET /api/v1/usage (API §5, §7.8)."""

from pydantic import BaseModel


class QuotaBucketResponse(BaseModel):
    """Remaining daily quota for one limit category."""

    limit: int
    used: int
    remaining: int


class RepoQuotaResponse(BaseModel):
    """Active repository slot allowance for a signed-in user."""

    limit: int
    used: int


class UsageLimitsPayload(BaseModel):
    """Grouped daily limits returned inside UsageResponse."""

    question: QuotaBucketResponse
    guide: QuotaBucketResponse | None = None


class UsageResponse(BaseModel):
    """Public quota summary returned by GET /api/v1/usage."""

    day: str
    resets_at: str
    limits: UsageLimitsPayload
    repos: RepoQuotaResponse | None = None
