"""Pydantic schemas for conversations, messages, citations, feedback, and starter questions."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.models.enums import FeedbackRating, SourceType


class ConversationSummary(BaseModel):
    """Public conversation summary (API §5)."""

    id: uuid.UUID
    repo_id: uuid.UUID
    preview: str | None = None
    created_at: datetime


class ConversationListResponse(BaseModel):
    """Paginated list envelope for GET /api/v1/repos/{repo_id}/conversations."""

    items: list[ConversationSummary]
    next_cursor: str | None = None


class CitationSummary(BaseModel):
    """Citation metadata attached to streamed/listed messages (API §5)."""

    id: uuid.UUID | None = None
    ordinal: int
    label: str
    source_type: str
    file_path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    commit_sha: str | None = None
    issue_number: int | None = None
    github_url: str | None = None


class CitationDetail(CitationSummary):
    """Full citation payload returned by GET /api/v1/citations/{citation_id}."""

    id: uuid.UUID
    snippet: str


class MessageSummary(BaseModel):
    """Public message item returned by GET /api/v1/conversations/{conversation_id} (API §5)."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    status: str
    partially_unsupported: bool
    citations: list[CitationSummary]
    my_feedback: str | None = None
    created_at: datetime


class ConversationDetailResponse(BaseModel):
    """Detail response for GET /api/v1/conversations/{conversation_id}."""

    conversation: ConversationSummary
    messages: list[MessageSummary]


class MessageFilters(BaseModel):
    """Optional retrieval filters supplied with a question (API §7.5)."""

    source_types: list[SourceType] | None = None
    path_prefix: str | None = Field(default=None, max_length=300)

    @field_validator("path_prefix")
    @classmethod
    def validate_path_prefix(cls, value: str | None) -> str | None:
        """Normalize forward-slash path prefix and reject backslashes or traversal segments."""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if "\\" in cleaned:
            raise ValueError("path_prefix must use forward slashes only")
        normalized = cleaned.lstrip("/")
        if any(segment == ".." for segment in normalized.split("/")):
            raise ValueError("path_prefix must not contain '..'")
        return normalized or None


class CreateMessageRequest(BaseModel):
    """Request body for POST /api/v1/conversations/{conversation_id}/messages."""

    content: str
    filters: MessageFilters | None = None

    @field_validator("content")
    @classmethod
    def validate_content(cls, value: str) -> str:
        """Trim content and enforce 1..2000 characters (API §7.5)."""
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("content must not be empty")
        if len(trimmed) > 2000:
            raise ValueError("content must be at most 2000 characters")
        return trimmed


class PutFeedbackRequest(BaseModel):
    """Request body for PUT /api/v1/messages/{message_id}/feedback."""

    rating: FeedbackRating
    comment: str | None = Field(default=None, max_length=2000)

    @field_validator("comment")
    @classmethod
    def normalize_comment(cls, value: str | None) -> str | None:
        if value is None:
            return None
        trimmed = value.strip()
        if len(trimmed) > 2000:
            raise ValueError("comment must be at most 2000 characters")
        return trimmed or None


class FeedbackResponse(BaseModel):
    """Response body for PUT /api/v1/messages/{message_id}/feedback."""

    message_id: uuid.UUID
    rating: str
    comment: str | None = None
    created_at: datetime


class StarterQuestionsResponse(BaseModel):
    """Response body for GET /api/v1/repos/{repo_id}/starter-questions."""

    items: list[str]
