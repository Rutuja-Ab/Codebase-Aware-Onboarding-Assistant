"""Lean job repository for status and stage updates (Phase 3)."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import JobStage, JobStatus, JobType
from app.models.job import Job
from app.models.repository import Repository


def create_job(
    session: Session,
    *,
    repo_id: uuid.UUID,
    job_type: JobType,
    target_sha: str | None = None,
    max_attempts: int = 3,
) -> Job:
    """Insert a new queued job for repo_id (enforced to one active job by DB index)."""
    job = Job(
        repo_id=repo_id,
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
