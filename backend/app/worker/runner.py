"""Lean stage runner executing job stages and recording status/failures (Phase 3)."""

import logging
from collections.abc import Callable, Sequence

from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.enums import JobStage
from app.models.job import Job
from app.providers.errors import ProviderError
from app.repositories.jobs import fail_job, start_job, succeed_job, update_job_stage

logger = logging.getLogger(__name__)

class RepositoryDeletedCancellation(Exception):
    """Raised when a running job detects that its parent repository was deleted."""


StageStep = tuple[JobStage, Callable[[], None]]


def run_job_stages(
    session: Session,
    *,
    job: Job,
    stages: Sequence[StageStep],
) -> Job:
    """Execute ordered job stages, updating job status/stage and catching failures cleanly."""
    if not stages:
        raise ValueError("stages must not be empty")

    start_job(session, job=job, stage=stages[0][0])

    try:
        for stage, step_fn in stages:
            update_job_stage(session, job=job, stage=stage)
            step_fn()
    except RepositoryDeletedCancellation:
        logger.info(
            "Job canceled because parent repository was deleted",
            extra={"job_id": str(job.id)},
        )
        raise
    except ProviderError as exc:
        logger.warning(
            "Job failed on provider error",
            extra={
                "job_id": str(job.id),
                "stage": job.stage,
                "error_code": exc.code.value,
                "is_transient": exc.is_transient,
            },
        )
        return fail_job(
            session,
            job=job,
            error_code=exc.code.value,
            error_detail=exc.message,
        )
    except AppError as exc:
        logger.warning(
            "Job failed on domain error",
            extra={
                "job_id": str(job.id),
                "stage": job.stage,
                "error_code": exc.code.value,
            },
        )
        return fail_job(
            session,
            job=job,
            error_code=exc.code.value,
            error_detail=exc.message,
        )
    except Exception as exc:
        logger.exception(
            "Job failed with unexpected error",
            extra={"job_id": str(job.id), "stage": job.stage},
            exc_info=exc,
        )
        return fail_job(
            session,
            job=job,
            error_code=ErrorCode.INTERNAL_ERROR.value,
            error_detail="Unexpected worker error.",
        )

    return succeed_job(session, job=job)
