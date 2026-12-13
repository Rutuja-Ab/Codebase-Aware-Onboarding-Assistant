"""Repository and background-job lifecycle services (API §7.1-7.4, §7.8)."""

import base64
import uuid
from datetime import UTC, datetime

from fastapi import status
from sqlalchemy.orm import Session

from app.core.errors import (
    AppError,
    ConflictError,
    ErrorCode,
    NotFoundError,
    RateLimitExceededError,
    ValidationDomainError,
)
from app.models.enums import ChunkingStrategy, JobStatus, JobType, RepoStatus
from app.models.job import Job
from app.models.repository import Repository
from app.providers.errors import ProviderError
from app.providers.github.base import GitHubClient
from app.repositories.chunks import delete_staged_chunks_for_job
from app.repositories.jobs import (
    create_job,
    get_latest_job_for_repo,
    get_latest_jobs_for_repos,
    has_active_job_for_repo,
)
from app.repositories.repositories import (
    delete_repository_for_owner,
    get_owned_repo_by_name,
    get_repository_by_id_unscoped,
    get_sample_repository,
    list_repositories_for_owner,
    mark_repository_failed_if_never_ready,
)
from app.services.auth.identity import (
    CallerIdentity,
    authorize_job_owner,
    authorize_repo_owner,
    authorize_repo_read,
    require_authenticated_user,
)
from app.services.ingestion.github_url import parse_github_repo_url
from app.services.usage.service import check_reindex_cooldown, check_repo_limit
from app.schemas.repos import (
    CreateRepoResponse,
    JobErrorItem,
    JobProgress,
    JobResponse,
    JobSummary,
    JobWarningItem,
    RepoCapabilities,
    RepoCounts,
    RepoListResponse,
    RepositorySummary,
    SampleRepoResponse,
)


def _encode_cursor(created_at: datetime, repo_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{repo_id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    padding = "=" * (-len(cursor) % 4)
    try:
        decoded = base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")
        ts_raw, id_raw = decoded.split("|", 1)
        return datetime.fromisoformat(ts_raw), uuid.UUID(id_raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid pagination cursor.",
        ) from exc


def build_job_summary(job: Job, *, is_latest: bool) -> JobSummary:
    """Convert ORM Job into public JobSummary schema (API §5)."""
    warnings = [
        JobWarningItem(path=str(item.get("path", "")), reason=str(item.get("reason", "")))
        for item in (job.warnings or [])
        if isinstance(item, dict)
    ]
    error = (
        JobErrorItem(
            code=job.error_code,
            message=job.error_detail or "Job execution failed.",
        )
        if job.error_code
        else None
    )
    return JobSummary(
        id=job.id,
        repo_id=job.repo_id,
        type=job.type,
        status=job.status,
        stage=job.stage,
        progress=JobProgress(done=job.progress_done, total=job.progress_total),
        warnings=warnings,
        error=error,
        can_retry=bool(is_latest and job.status == JobStatus.FAILED.value),
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def build_repo_summary(
    repo: Repository,
    *,
    latest_job: Job | None,
    is_owner: bool,
) -> RepositorySummary:
    """Convert ORM Repository and optional latest_job into public RepositorySummary."""
    latest_summary = build_job_summary(latest_job, is_latest=True) if latest_job else None
    has_active = latest_job is not None and latest_job.status in (
        JobStatus.QUEUED.value,
        JobStatus.RUNNING.value,
    )
    is_ready = repo.status == RepoStatus.READY.value
    can_mutate = is_owner and (not repo.is_sample)

    return RepositorySummary(
        id=repo.id,
        github_owner=repo.github_owner,
        github_name=repo.github_name,
        default_branch=repo.default_branch,
        status=repo.status,
        indexed_sha=repo.indexed_sha,
        last_indexed_at=repo.last_indexed_at,
        counts=RepoCounts(
            files=repo.files_indexed,
            chunks=repo.chunks_published,
            commits=repo.commits_indexed,
            issues_prs=repo.issues_indexed,
        ),
        is_sample=repo.is_sample,
        error_summary=repo.error_summary,
        latest_job=latest_summary,
        capabilities=RepoCapabilities(
            can_ask=is_ready,
            can_reindex=can_mutate and is_ready and (not has_active),
            can_delete=can_mutate,
            can_generate_guide=can_mutate and is_ready and (not has_active),
        ),
        created_at=repo.created_at,
    )


def _map_github_provider_error(exc: ProviderError) -> AppError:
    if exc.code in (ErrorCode.REPO_NOT_FOUND_ON_GITHUB, ErrorCode.REPO_NOT_PUBLIC):
        return ValidationDomainError(code=exc.code, message=exc.message)
    if exc.code == ErrorCode.GITHUB_RATE_LIMITED:
        return RateLimitExceededError(
            code=ErrorCode.GITHUB_RATE_LIMITED,
            message=exc.message,
            retry_after=exc.retry_after or 60,
        )
    if exc.code == ErrorCode.UPSTREAM_TIMEOUT:
        return AppError(
            code=ErrorCode.UPSTREAM_TIMEOUT,
            http_status=status.HTTP_504_GATEWAY_TIMEOUT,
            message=exc.message,
        )
    return AppError(
        code=ErrorCode.GITHUB_UNAVAILABLE,
        http_status=status.HTTP_502_BAD_GATEWAY,
        message=exc.message,
    )


def create_user_repository(
    session: Session,
    *,
    caller: CallerIdentity,
    raw_url: str,
    github: GitHubClient,
    max_repos_per_user: int,
    max_source_mb: int,
) -> CreateRepoResponse:
    """Validate URL, enforce quota/duplicate rules, fetch metadata, and enqueue indexing."""
    user_id = require_authenticated_user(caller)
    owner, name = parse_github_repo_url(raw_url, allow_shorthand=True)
    check_repo_limit(session, owner_user_id=user_id, max_repos=max_repos_per_user)

    existing = get_owned_repo_by_name(
        session,
        owner_user_id=user_id,
        github_owner=owner,
        github_name=name,
    )
    if existing is not None:
        raise ConflictError(
            code=ErrorCode.REPO_ALREADY_ADDED,
            message=f"Repository {owner}/{name} is already in your workspace.",
            details={"repo_id": str(existing.id)},
        )

    try:
        metadata = github.get_repo_metadata(owner=owner, name=name)
    except ProviderError as exc:
        raise _map_github_provider_error(exc) from exc

    if metadata.is_private:
        raise ValidationDomainError(
            code=ErrorCode.REPO_NOT_PUBLIC,
            message=f"Repository {metadata.owner}/{metadata.name} is private.",
        )

    max_kb = max_source_mb * 1024
    if metadata.size_kb > max_kb:
        size_mb = round(metadata.size_kb / 1024.0, 2)
        raise ValidationDomainError(
            code=ErrorCode.REPO_TOO_LARGE,
            message=f"Repository exceeds {max_source_mb} MB source limit.",
            details={"limit_mb": max_source_mb, "size_mb": size_mb},
        )

    repo = Repository(
        owner_user_id=user_id,
        is_sample=False,
        chunking_strategy=ChunkingStrategy.AST.value,
        github_owner=metadata.owner,
        github_name=metadata.name,
        default_branch=metadata.default_branch,
        status=RepoStatus.QUEUED.value,
    )
    session.add(repo)
    session.flush()

    job = create_job(
        session,
        repo_id=repo.id,
        job_type=JobType.INDEX_FULL,
        target_sha=metadata.head_sha,
    )
    return CreateRepoResponse(
        repo=build_repo_summary(repo, latest_job=job, is_owner=True),
        job=build_job_summary(job, is_latest=True),
    )


def list_user_repositories(
    session: Session,
    *,
    caller: CallerIdentity,
    limit: int = 20,
    cursor: str | None = None,
) -> RepoListResponse:
    """List AST repositories owned by caller newest first with cursor pagination."""
    user_id = require_authenticated_user(caller)
    bounded_limit = max(1, min(limit, 100))
    cursor_created_at: datetime | None = None
    cursor_id: uuid.UUID | None = None
    if cursor:
        cursor_created_at, cursor_id = _decode_cursor(cursor)

    rows = list_repositories_for_owner(
        session,
        owner_user_id=user_id,
        limit=bounded_limit + 1,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
    )
    has_more = len(rows) > bounded_limit
    page_rows = rows[:bounded_limit]
    latest_map = get_latest_jobs_for_repos(session, repo_ids=[r.id for r in page_rows])

    items = [
        build_repo_summary(repo, latest_job=latest_map.get(repo.id), is_owner=True)
        for repo in page_rows
    ]
    next_cursor = (
        _encode_cursor(page_rows[-1].created_at, page_rows[-1].id)
        if has_more and page_rows
        else None
    )
    return RepoListResponse(items=items, next_cursor=next_cursor)


def get_repo_detail(
    session: Session,
    *,
    caller: CallerIdentity,
    repo_id: uuid.UUID,
) -> RepositorySummary:
    """Fetch repository detail for owner or anyone for the sample repo (API §7.2)."""
    repo = authorize_repo_read(session, repo_id=repo_id, caller=caller, allow_sample=True)
    latest_job = get_latest_job_for_repo(session, repo_id=repo.id)
    is_owner = caller.user_id is not None and repo.owner_user_id == caller.user_id
    return build_repo_summary(repo, latest_job=latest_job, is_owner=is_owner)


def delete_user_repository(
    session: Session,
    *,
    caller: CallerIdentity,
    repo_id: uuid.UUID,
) -> None:
    """Hard-delete an owned repository (404 for non-owners or sample repo, API §7.3)."""
    repo = authorize_repo_owner(session, repo_id=repo_id, caller=caller)
    assert caller.user_id is not None
    delete_repository_for_owner(session, repo_id=repo.id, owner_user_id=caller.user_id)


def trigger_reindex(
    session: Session,
    *,
    caller: CallerIdentity,
    repo_id: uuid.UUID,
    reindex_cooldown_minutes: int,
) -> JobResponse:
    """Enqueue an incremental re-index job for a ready owned repository (API §7.4)."""
    repo = authorize_repo_owner(session, repo_id=repo_id, caller=caller)
    if repo.status != RepoStatus.READY.value:
        raise ConflictError(
            code=ErrorCode.REPO_NOT_READY,
            message="Repository must finish initial indexing before re-indexing.",
        )
    if has_active_job_for_repo(session, repo_id=repo.id):
        raise ConflictError(
            code=ErrorCode.JOB_IN_PROGRESS,
            message="An indexing job is already in progress for this repository.",
        )
    check_reindex_cooldown(
        session,
        repo_id=repo.id,
        cooldown_minutes=reindex_cooldown_minutes,
    )

    job = create_job(
        session,
        repo_id=repo.id,
        job_type=JobType.INDEX_INCREMENTAL,
        target_sha=None,
    )
    return JobResponse(job=build_job_summary(job, is_latest=True))


def get_job_detail(
    session: Session,
    *,
    caller: CallerIdentity,
    job_id: uuid.UUID,
) -> JobSummary:
    """Fetch job status owned via parent repository (API §7.4)."""
    job = authorize_job_owner(session, job_id=job_id, caller=caller)
    latest = get_latest_job_for_repo(session, repo_id=job.repo_id)
    is_latest = latest is not None and latest.id == job.id
    return build_job_summary(job, is_latest=is_latest)


def retry_job(
    session: Session,
    *,
    caller: CallerIdentity,
    job_id: uuid.UUID,
) -> JobSummary:
    """Create a new job retrying a failed latest job (409 job_not_retryable otherwise)."""
    job = authorize_job_owner(session, job_id=job_id, caller=caller)
    latest = get_latest_job_for_repo(session, repo_id=job.repo_id)
    if latest is None or latest.id != job.id or job.status != JobStatus.FAILED.value:
        raise ConflictError(
            code=ErrorCode.JOB_NOT_RETRYABLE,
            message="Only the latest failed job of a repository can be retried.",
        )
    if has_active_job_for_repo(session, repo_id=job.repo_id):
        raise ConflictError(
            code=ErrorCode.JOB_IN_PROGRESS,
            message="An indexing job is already in progress for this repository.",
        )

    new_job = create_job(
        session,
        repo_id=job.repo_id,
        job_type=JobType(job.type),
        target_sha=job.target_sha,
        guide_id=job.guide_id,
        max_attempts=job.max_attempts,
    )
    return build_job_summary(new_job, is_latest=True)


def cancel_job(
    session: Session,
    *,
    caller: CallerIdentity,
    job_id: uuid.UUID,
) -> JobSummary:
    """Stop a queued or running indexing job safely without leaving staged data behind."""
    job = authorize_job_owner(session, job_id=job_id, caller=caller)
    if job.status not in (JobStatus.QUEUED.value, JobStatus.RUNNING.value):
        raise ConflictError(
            code=ErrorCode.JOB_NOT_CANCELABLE,
            message="Only a queued or running job can be stopped.",
        )

    job.status = JobStatus.FAILED.value
    job.error_code = "job_canceled"
    job.error_detail = "Indexing stopped by user."
    job.finished_at = datetime.now(UTC)
    job.locked_by = None
    job.lease_expires_at = None
    delete_staged_chunks_for_job(session, job_id=job.id)

    repo = get_repository_by_id_unscoped(session, repo_id=job.repo_id)
    if repo is not None and job.type in (
        JobType.INDEX_FULL.value,
        JobType.INDEX_INCREMENTAL.value,
    ):
        mark_repository_failed_if_never_ready(
            session,
            repo=repo,
            error_summary="Indexing stopped by user.",
        )

    session.flush()
    latest = get_latest_job_for_repo(session, repo_id=job.repo_id)
    is_latest = latest is not None and latest.id == job.id
    return build_job_summary(job, is_latest=is_latest)


def get_sample_repo_detail(session: Session) -> SampleRepoResponse:
    """Return the seeded public sample repository summary, or 404 if none exists."""
    sample = get_sample_repository(session)
    if sample is None:
        raise NotFoundError("Sample repository is not seeded.")
    return SampleRepoResponse(
        id=sample.id,
        github_owner=sample.github_owner,
        github_name=sample.github_name,
        default_branch=sample.default_branch,
        status=sample.status,
        indexed_sha=sample.indexed_sha,
    )
