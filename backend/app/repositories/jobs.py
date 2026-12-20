"""Lean job repository for status and stage updates (Phase 3)."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import delete, desc, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.core.errors import ErrorCode
from app.models.chunk import Chunk
from app.models.enums import ChunkState, JobStage, JobStatus, JobType
from app.models.job import Job
from app.models.repository import Repository


def create_job(
    session: Session,
    *,
    repo_id: uuid.UUID,
    job_type: JobType,
    target_sha: str | None = None,
    guide_id: uuid.UUID | None = None,
    max_attempts: int = 3,
) -> Job:
    """Insert a new queued job for repo_id (enforced to one active job by DB index)."""
    job = Job(
        repo_id=repo_id,
        guide_id=guide_id,
        type=job_type.value,
        status=JobStatus.QUEUED.value,
        target_sha=target_sha,
        max_attempts=max_attempts,
    )
    session.add(job)
    session.flush()
    return job


def get_job_for_owner(
    session: Session,
    *,
    job_id: uuid.UUID,
    caller_user_id: uuid.UUID,
) -> Job | None:
    """Fetch a job only if its parent repository is owned by caller_user_id (DATABASE §7)."""
    stmt = (
        select(Job)
        .join(Repository, Job.repo_id == Repository.id)
        .where(Job.id == job_id, Repository.owner_user_id == caller_user_id)
    )
    return session.scalar(stmt)


def start_job(session: Session, *, job: Job, stage: JobStage) -> Job:
    """Transition a job to running at the given initial stage."""
    job.status = JobStatus.RUNNING.value
    job.stage = stage.value
    if job.started_at is None:
        job.started_at = datetime.now(UTC)
    session.flush()
    return job


def update_job_stage(
    session: Session,
    *,
    job: Job,
    stage: JobStage,
    progress_done: int = 0,
    progress_total: int | None = None,
) -> Job:
    """Record the current pipeline stage and progress counters on a running job."""
    job.stage = stage.value
    job.progress_done = progress_done
    job.progress_total = progress_total
    session.flush()
    return job


def succeed_job(session: Session, *, job: Job) -> Job:
    """Mark a job as succeeded with completion timestamp."""
    job.status = JobStatus.SUCCEEDED.value
    job.finished_at = datetime.now(UTC)
    session.flush()
    return job


def fail_job(
    session: Session,
    *,
    job: Job,
    error_code: str,
    error_detail: str,
) -> Job:
    """Mark a job as failed with a stable error code and user-safe detail."""
    job.status = JobStatus.FAILED.value
    job.error_code = error_code
    job.error_detail = error_detail
    job.finished_at = datetime.now(UTC)
    session.flush()
    return job


def is_job_canceled(session: Session, *, job_id: uuid.UUID) -> bool:
    """Return True if job_id no longer exists or was marked failed/canceled externally."""
    job_status = session.scalar(select(Job.status).where(Job.id == job_id))
    return job_status is None or job_status == JobStatus.FAILED.value


def record_job_warnings(
    session: Session,
    *,
    job: Job,
    warnings: Sequence[dict[str, str]],
    max_warnings: int = 50,
) -> Job:
    """Store capped parse-fallback warnings on job.warnings."""
    job.warnings = list(warnings)[:max_warnings]
    session.flush()
    return job


def get_latest_index_job_created_at(
    session: Session,
    *,
    repo_id: uuid.UUID,
) -> datetime | None:
    """Return created_at of the newest index_full/index_incremental job for repo_id."""
    stmt = (
        select(Job.created_at)
        .where(
            Job.repo_id == repo_id,
            Job.type.in_([JobType.INDEX_FULL.value, JobType.INDEX_INCREMENTAL.value]),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    return session.scalar(stmt)


def get_latest_job_for_repo(session: Session, *, repo_id: uuid.UUID) -> Job | None:
    """Return the newest job of any type for repo_id, or None."""
    stmt = (
        select(Job)
        .where(Job.repo_id == repo_id)
        .order_by(desc(Job.created_at), desc(Job.id))
        .limit(1)
    )
    return session.scalar(stmt)


def get_latest_jobs_for_repos(
    session: Session,
    *,
    repo_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, Job]:
    """Return newest job per repo_id for list views without N+1 queries."""
    if not repo_ids:
        return {}
    stmt = (
        select(Job)
        .where(Job.repo_id.in_(list(repo_ids)))
        .order_by(Job.repo_id.asc(), desc(Job.created_at), desc(Job.id))
    )
    latest: dict[uuid.UUID, Job] = {}
    for job in session.scalars(stmt).all():
        if job.repo_id not in latest:
            latest[job.repo_id] = job
    return latest


def has_active_job_for_repo(session: Session, *, repo_id: uuid.UUID) -> bool:
    """Return True if repo_id currently has a queued or running job."""
    return get_active_job_for_repo(session, repo_id=repo_id) is not None


def has_pending_jobs(session: Session) -> bool:
    """Return True if any queued or running job exists across all repositories."""
    stmt = (
        select(Job.id)
        .where(Job.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]))
        .limit(1)
    )
    return session.scalar(stmt) is not None


def get_active_job_for_repo(session: Session, *, repo_id: uuid.UUID) -> Job | None:
    """Return the active queued or running job for repo_id, if one exists."""
    stmt = (
        select(Job)
        .where(
            Job.repo_id == repo_id,
            Job.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
        )
        .limit(1)
    )
    return session.scalar(stmt)


def claim_next_queued_job(
    session: Session,
    *,
    worker_id: str,
    lease_seconds: int = 300,
    job_types: Sequence[str] | None = None,
) -> Job | None:
    """Atomically claim one ready queued job using FOR UPDATE SKIP LOCKED."""
    now = datetime.now(UTC)
    predicates = [Job.status == JobStatus.QUEUED.value, Job.run_after <= now]
    if job_types is not None:
        predicates.append(Job.type.in_(list(job_types)))
    stmt = (
        select(Job)
        .where(*predicates)
        .order_by(Job.run_after.asc(), Job.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    job = session.scalar(stmt)
    if job is None:
        return None
    job.status = JobStatus.RUNNING.value
    job.attempt += 1
    job.locked_by = worker_id
    job.lease_expires_at = now + timedelta(seconds=lease_seconds)
    job.heartbeat_at = now
    if job.started_at is None:
        job.started_at = now
    session.flush()
    return job


def purge_old_jobs(session: Session, *, before_dt: datetime) -> int:
    """Delete terminal jobs older than before_dt while always keeping each repo's newest job."""
    latest_per_repo = (
        select(Job.id)
        .distinct(Job.repo_id)
        .order_by(Job.repo_id.asc(), desc(Job.created_at), desc(Job.id))
    )
    stmt = delete(Job).where(
        Job.created_at < before_dt,
        Job.status.in_([JobStatus.SUCCEEDED.value, JobStatus.FAILED.value]),
        Job.id.notin_(latest_per_repo),
    )
    result = session.execute(stmt)
    session.flush()
    return int(cast(CursorResult[Any], result).rowcount or 0)


def recover_stale_running_jobs(
    session: Session,
    *,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Re-queue or fail running jobs whose worker lease expired (worker crash recovery).

    Deletes any staged chunks left behind by the crashed attempt and marks never-ready
    repositories as failed only when attempts are exhausted (leaving ready repos intact).
    Returns (requeued_count, failed_count).
    """
    current_now = now or datetime.now(UTC)
    stmt = (
        select(Job)
        .where(
            Job.status == JobStatus.RUNNING.value,
            Job.lease_expires_at.is_not(None),
            Job.lease_expires_at < current_now,
        )
        .with_for_update(skip_locked=True)
    )
    stale_jobs = list(session.scalars(stmt).all())
    requeued = 0
    failed = 0

    for job in stale_jobs:
        session.execute(
            delete(Chunk).where(
                Chunk.job_id == job.id,
                Chunk.state == ChunkState.STAGED.value,
            )
        )
        job.locked_by = None
        job.lease_expires_at = None
        job.heartbeat_at = None

        if job.attempt < job.max_attempts:
            job.status = JobStatus.QUEUED.value
            job.stage = None
            job.run_after = current_now
            requeued += 1
        else:
            detail = "Worker lease expired after maximum attempts."
            job.status = JobStatus.FAILED.value
            job.error_code = ErrorCode.INTERNAL_ERROR.value
            job.error_detail = detail
            job.finished_at = current_now
            repo = session.get(Repository, job.repo_id)
            if repo is not None and repo.indexed_sha is None:
                repo.status = "failed"
                repo.error_summary = detail
            failed += 1

    if stale_jobs:
        session.flush()
    return requeued, failed
