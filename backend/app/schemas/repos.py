"""Pydantic schemas for repository, job, and sample endpoints (API §5, §7.1-7.4, §7.8)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class CreateRepoRequest(BaseModel):
    """Request body for POST /api/v1/repos."""

    url: str = Field(..., min_length=1, max_length=200)


class JobProgress(BaseModel):
    """Stage progress counters for a background job."""

    done: int
    total: int | None = None


class JobWarningItem(BaseModel):
    """Parse fallback warning surfaced on a job summary."""

    path: str
    reason: str


class JobErrorItem(BaseModel):
    """User-safe failure code and message for a failed job."""

    code: str
    message: str


class JobSummary(BaseModel):
    """Public job summary (API §5)."""

    id: uuid.UUID
    repo_id: uuid.UUID
    type: str
    status: str
    stage: str | None = None
    progress: JobProgress
    warnings: list[JobWarningItem]
    error: JobErrorItem | None = None
    can_retry: bool
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RepoCounts(BaseModel):
    """Published item counts for a repository."""

    files: int
    chunks: int
    commits: int
    issues_prs: int


class RepoCapabilities(BaseModel):
    """Server-computed UI hints (never replaces server authorization)."""

    can_ask: bool
    can_reindex: bool
    can_delete: bool
    can_generate_guide: bool


class RepositorySummary(BaseModel):
    """Public repository summary returned by list and detail endpoints (API §5)."""

    id: uuid.UUID
    github_owner: str
    github_name: str
    default_branch: str
    status: str
    indexed_sha: str | None = None
    last_indexed_at: datetime | None = None
    counts: RepoCounts
    is_sample: bool
    error_summary: str | None = None
    latest_job: JobSummary | None = None
    capabilities: RepoCapabilities
    created_at: datetime


class RepoListResponse(BaseModel):
    """Paginated list envelope for GET /api/v1/repos."""

    items: list[RepositorySummary]
    next_cursor: str | None = None


class CreateRepoResponse(BaseModel):
    """202 response body for POST /api/v1/repos."""

    repo: RepositorySummary
    job: JobSummary


class JobResponse(BaseModel):
    """Single-job response envelope for GET /jobs/{id} and POST /jobs/{id}/retry."""

    job: JobSummary


class SampleRepoResponse(BaseModel):
    """Public sample repository summary for GET /api/v1/sample (API §7.8)."""

    id: uuid.UUID
    github_owner: str
    github_name: str
    default_branch: str
    status: str
    indexed_sha: str | None = None


class FileSummary(BaseModel):
    """Published code/doc file entry for GET /api/v1/repos/{repo_id}/files (API §5)."""

    path: str
    language: str | None = None
    chunk_count: int
    chunking_method: str


class FileInspectorSummary(BaseModel):
    """Repo-wide AST vs fallback file counts (API §7.7)."""

    ast_files: int
    fallback_files: int


class RepoFilesResponse(BaseModel):
    """Paginated file listing for GET /api/v1/repos/{repo_id}/files."""

    items: list[FileSummary]
    next_cursor: str | None = None
    summary: FileInspectorSummary


class InspectorChunk(BaseModel):
    """Read-only chunk payload for GET /api/v1/repos/{repo_id}/files/chunks (no vectors/hashes)."""

    chunk_index: int
    symbol_name: str | None = None
    qualified_symbol_name: str | None = None
    symbol_kind: str | None = None
    parent_symbol: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    chunking_method: str
    token_count: int
    text: str


class FileChunksResponse(BaseModel):
    """Ordered chunks of one inspected file."""

    path: str
    items: list[InspectorChunk]
