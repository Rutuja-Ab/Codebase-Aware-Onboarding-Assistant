"""Pydantic schemas for the shared API error envelope (API §1.2)."""

from typing import Any

from pydantic import BaseModel


class ErrorBody(BaseModel):
    """Inner error payload returned for every non-2xx API response."""

    code: str
    message: str
    details: dict[str, Any] | None = None
    retry_after: int | None = None
    request_id: str


class ErrorEnvelope(BaseModel):
    """Top-level error wrapper."""

    error: ErrorBody
