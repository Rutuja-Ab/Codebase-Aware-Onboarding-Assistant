"""Sample seeding and retention cleanup services (DATABASE §9.3, §13, Phase 21)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ErrorCode
from app.models.enums import ChunkingStrategy, JobStatus, JobType, RepoStatus
from app.providers.embeddings.base import EmbeddingClient
from app.providers.github.base import GitHubClient
from app.repositories.chunks import purge_orphan_staged_chunks
from app.repositories.jobs import (
    create_job,
    get_active_job_for_repo,
    has_active_job_for_repo,
    purge_old_jobs,
)
from app.repositories.repositories import get_or_create_system_repository, get_sample_repository
from app.repositories.sessions import purge_expired_sessions
from app.repositories.usage import purge_old_usage_counters
from app.services.ingestion.fetch import fetch_validated_metadata
from app.services.ingestion.github_url import parse_github_repo_url
from app.services.ingestion.pipeline import index_repository


@dataclass(frozen=True, slots=True)
class SampleSeedResult:
    """Outcome summary returned by seed_sample_repository."""

    repo_id: str
    repo_slug: str
    action: str
    job_id: str | None
    indexed_sha: str | None
    chunks_published: int
    error_code: str | None = None
    error_detail: str | None = None


@dataclass(frozen=True, slots=True)
class CleanupResult:
    """Row counts deleted by one retention cleanup sweep (DATABASE §9.3)."""

    expired_sessions: int
    old_usage_counters: int
    orphan_staged_chunks: int
    old_jobs: int


def seed_sample_repository(
    session: Session,
    *,
    github_url: str,
    github: GitHubClient,
    embedder: EmbeddingClient | None,
    embedding_model: str,
    embedding_dim: int,
    chunk_max_tokens: int = 512,
    cpp_extensions: Sequence[str] | None = None,
    max_source_files: int = 2000,
    max_source_mb: int = 50,
    embed_batch_size: int = 32,
    enqueue_only: bool = False,
    replace: bool = False,
) -> SampleSeedResult:
    """Idempotently create and index (or enqueue) the single public sample repository."""
    owner, name = parse_github_repo_url(github_url)
    metadata = fetch_validated_metadata(
        github,
        owner=owner,
        name=name,
        max_source_mb=max_source_mb,
    )

    existing_sample = get_sample_repository(session)
    if existing_sample is not None:
        same_repo = (
            existing_sample.github_owner.lower() == metadata.owner.lower()
            and existing_sample.github_name.lower() == metadata.name.lower()
            and existing_sample.chunking_strategy == ChunkingStrategy.AST.value
        )
        if not same_repo:
            if not replace:
                raise ConflictError(
                    code=ErrorCode.REPO_ALREADY_ADDED,
                    message=(
                        f"Sample repository {existing_sample.github_owner}/"
                        f"{existing_sample.github_name} is already seeded. "
                        "Pass --replace to switch sample repositories."
                    ),
                )
            existing_sample.is_sample = False
            session.flush()
            repo = get_or_create_system_repository(
                session,
                github_owner=metadata.owner,
                github_name=metadata.name,
                default_branch=metadata.default_branch,
                is_sample=True,
                chunking_strategy=ChunkingStrategy.AST,
            )
            repo.is_sample = True
            session.flush()
        else:
            repo = existing_sample
    else:
        repo = get_or_create_system_repository(
            session,
            github_owner=metadata.owner,
            github_name=metadata.name,
            default_branch=metadata.default_branch,
            is_sample=True,
            chunking_strategy=ChunkingStrategy.AST,
        )
        repo.is_sample = True
        session.flush()

    slug = f"{repo.github_owner}/{repo.github_name}"
    already_current = (
        repo.status == RepoStatus.READY.value
        and repo.indexed_sha == metadata.head_sha
        and repo.embedding_model == embedding_model
        and repo.embedding_dim == embedding_dim
    )
    if already_current:
        return SampleSeedResult(
            repo_id=str(repo.id),
            repo_slug=slug,
            action="already_ready",
            job_id=None,
            indexed_sha=repo.indexed_sha,
            chunks_published=repo.chunks_published,
        )

    if enqueue_only:
        if has_active_job_for_repo(session, repo_id=repo.id):
            return SampleSeedResult(
                repo_id=str(repo.id),
                repo_slug=slug,
                action="already_queued",
                job_id=None,
                indexed_sha=repo.indexed_sha,
                chunks_published=repo.chunks_published,
            )
        job = create_job(
            session,
            repo_id=repo.id,
            job_type=JobType.INDEX_FULL,
            target_sha=metadata.head_sha,
        )
        return SampleSeedResult(
            repo_id=str(repo.id),
            repo_slug=slug,
            action="enqueued",
            job_id=str(job.id),
            indexed_sha=repo.indexed_sha,
            chunks_published=repo.chunks_published,
        )

    if embedder is None:
        raise ValueError("embedder is required when enqueue_only is False")

    existing_active = get_active_job_for_repo(session, repo_id=repo.id)
    if existing_active is not None and existing_active.status == JobStatus.RUNNING.value:
        raise ConflictError(
            code=ErrorCode.JOB_IN_PROGRESS,
            message="An indexing job is already running for the sample repository.",
        )

    run_result = index_repository(
        session,
        repo=repo,
        github=github,
        embedder=embedder,
        embedding_model=embedding_model,
        chunk_max_tokens=chunk_max_tokens,
        cpp_extensions=cpp_extensions,
        max_source_files=max_source_files,
        max_source_mb=max_source_mb,
        embed_batch_size=embed_batch_size,
        existing_job=existing_active,
    )
    session.refresh(repo)
    return SampleSeedResult(
        repo_id=str(repo.id),
        repo_slug=slug,
        action="indexed" if run_result.status == "succeeded" else "failed",
        job_id=run_result.job_id,
        indexed_sha=repo.indexed_sha,
        chunks_published=repo.chunks_published,
        error_code=run_result.error_code,
        error_detail=run_result.error_detail,
    )


def run_retention_cleanup(
    session: Session,
    *,
    now: datetime | None = None,
    usage_retention_days: int = 7,
    job_retention_days: int = 30,
    staged_grace_hours: int = 1,
) -> CleanupResult:
    """Purge expired sessions/anon threads, old usage counters, orphan staged chunks, and old jobs."""
    current_now = now.astimezone(UTC) if now is not None else datetime.now(UTC)

    expired_sessions = purge_expired_sessions(session, now=current_now)
    before_day = current_now.date() - timedelta(days=usage_retention_days)
    old_usage_counters = purge_old_usage_counters(session, before_day=before_day)
    orphan_staged_chunks = purge_orphan_staged_chunks(
        session,
        stale_before=current_now - timedelta(hours=staged_grace_hours),
    )
    old_jobs = purge_old_jobs(
        session,
        before_dt=current_now - timedelta(days=job_retention_days),
    )

    return CleanupResult(
        expired_sessions=expired_sessions,
        old_usage_counters=old_usage_counters,
        orphan_staged_chunks=orphan_staged_chunks,
        old_jobs=old_jobs,
    )
