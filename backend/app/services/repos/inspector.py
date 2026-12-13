"""Read-only Chunk Inspector service for published code and documentation files (API §7.7)."""

import base64
import uuid

from sqlalchemy.orm import Session

from app.core.errors import ErrorCode, NotFoundError, ValidationDomainError
from app.repositories.chunks import (
    list_published_chunks_for_file,
    list_published_file_summaries,
)
from app.schemas.repos import (
    FileChunksResponse,
    FileInspectorSummary,
    FileSummary,
    InspectorChunk,
    RepoFilesResponse,
)
from app.services.auth.identity import CallerIdentity, authorize_repo_read

_MAX_INSPECTOR_PATH_LENGTH = 500
_ALLOWED_INSPECTOR_METHODS = frozenset({"ast", "fallback", "heading", "mixed"})


def normalize_inspector_path(
    raw: str | None,
    *,
    field_name: str,
    required: bool,
) -> str | None:
    """Validate and normalize a forward-slash repository metadata path or prefix (API §8.1)."""
    if raw is None:
        if required:
            raise ValidationDomainError(
                code=ErrorCode.VALIDATION_ERROR,
                message=f"{field_name} is required.",
                details={"fields": [{"field": field_name, "reason": "Field is required."}]},
            )
        return None

    cleaned = raw.strip()
    if not cleaned:
        if required:
            raise ValidationDomainError(
                code=ErrorCode.VALIDATION_ERROR,
                message=f"{field_name} must not be empty.",
                details={"fields": [{"field": field_name, "reason": "Must not be empty."}]},
            )
        return None

    if "\\" in cleaned:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message=f"{field_name} must use forward slashes only.",
            details={"fields": [{"field": field_name, "reason": "Backslashes are not allowed."}]},
        )

    normalized = cleaned.lstrip("/")
    if not normalized or len(normalized) > _MAX_INSPECTOR_PATH_LENGTH:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message=f"{field_name} has invalid length.",
            details={"fields": [{"field": field_name, "reason": "Invalid path length."}]},
        )

    if any(segment == ".." for segment in normalized.split("/")):
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message=f"{field_name} must not contain '..'.",
            details={"fields": [{"field": field_name, "reason": "Path traversal is not allowed."}]},
        )

    return normalized


def _encode_file_cursor(path: str) -> str:
    return base64.urlsafe_b64encode(path.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_file_cursor(cursor: str) -> str:
    padding = "=" * (-len(cursor) % 4)
    try:
        decoded = base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid pagination cursor.",
        ) from exc
    if not decoded:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid pagination cursor.",
        )
    return decoded


def list_repo_files(
    session: Session,
    *,
    caller: CallerIdentity,
    repo_id: uuid.UUID,
    path_prefix: str | None = None,
    language: str | None = None,
    method: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> RepoFilesResponse:
    """List sorted published files with chunk counts and chunking methods (O/Sample)."""
    repo = authorize_repo_read(session, repo_id=repo_id, caller=caller, allow_sample=True)
    normalized_prefix = normalize_inspector_path(
        path_prefix, field_name="path_prefix", required=False
    )
    cleaned_language = language.strip().lower() if language and language.strip() else None
    cleaned_method = method.strip().lower() if method and method.strip() else None
    if cleaned_method is not None and cleaned_method not in _ALLOWED_INSPECTOR_METHODS:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid method filter.",
            details={
                "fields": [
                    {
                        "field": "method",
                        "reason": "Must be one of ast, fallback, heading, mixed.",
                    }
                ]
            },
        )

    bounded_limit = max(1, min(limit, 100))
    cursor_path = _decode_file_cursor(cursor) if cursor else None

    rows, summary = list_published_file_summaries(
        session,
        repo_id=repo.id,
        path_prefix=normalized_prefix,
        language=cleaned_language,
        method=cleaned_method,
        cursor_path=cursor_path,
        limit=bounded_limit + 1,
    )
    has_more = len(rows) > bounded_limit
    page_rows = rows[:bounded_limit]
    next_cursor = _encode_file_cursor(page_rows[-1].path) if has_more and page_rows else None

    return RepoFilesResponse(
        items=[
            FileSummary(
                path=row.path,
                language=row.language,
                chunk_count=row.chunk_count,
                chunking_method=row.chunking_method,
            )
            for row in page_rows
        ],
        next_cursor=next_cursor,
        summary=FileInspectorSummary(
            ast_files=summary.ast_files,
            fallback_files=summary.fallback_files,
        ),
    )


def get_repo_file_chunks(
    session: Session,
    *,
    caller: CallerIdentity,
    repo_id: uuid.UUID,
    path: str,
) -> FileChunksResponse:
    """Return ordered published chunks of one file without embeddings or hashes (O/Sample)."""
    repo = authorize_repo_read(session, repo_id=repo_id, caller=caller, allow_sample=True)
    normalized_path = normalize_inspector_path(path, field_name="path", required=True)
    assert normalized_path is not None

    rows = list_published_chunks_for_file(
        session,
        repo_id=repo.id,
        file_path=normalized_path,
    )
    if not rows:
        raise NotFoundError("File not found in published index.")

    return FileChunksResponse(
        path=normalized_path,
        items=[
            InspectorChunk(
                chunk_index=row.chunk_index,
                symbol_name=row.symbol_name,
                qualified_symbol_name=row.qualified_symbol_name,
                symbol_kind=row.symbol_kind,
                parent_symbol=row.parent_symbol,
                start_line=row.start_line,
                end_line=row.end_line,
                chunking_method=row.chunking_method,
                token_count=row.token_count,
                text=row.text,
            )
            for row in rows
        ],
    )
