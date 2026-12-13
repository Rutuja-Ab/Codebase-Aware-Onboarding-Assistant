"""Background job status and retry endpoints under /api/v1 (API §4.3, §7.4)."""

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_caller_identity, get_db_session
from app.schemas.repos import JobResponse
from app.services.auth.identity import CallerIdentity
from app.services.repos.service import cancel_job, get_job_detail, retry_job


def build_jobs_router() -> APIRouter:
    """Create the /api/v1/jobs router."""
    router = APIRouter(prefix="/api/v1", tags=["jobs"])

    @router.get("/jobs/{job_id}", response_model=JobResponse)
    def read_job(
        job_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> JobResponse:
        return JobResponse(job=get_job_detail(db, caller=caller, job_id=job_id))

    @router.post(
        "/jobs/{job_id}/cancel",
        response_model=JobResponse,
        status_code=status.HTTP_200_OK,
    )
    def cancel_active_job(
        job_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> JobResponse:
        canceled = cancel_job(db, caller=caller, job_id=job_id)
        db.commit()
        return JobResponse(job=canceled)

    @router.post(
        "/jobs/{job_id}/retry",
        response_model=JobResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def retry_failed_job(
        job_id: uuid.UUID,
        response: Response,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> JobResponse:
        new_job = retry_job(db, caller=caller, job_id=job_id)
        db.commit()
        response.headers["Location"] = f"/api/v1/jobs/{new_job.id}"
        return JobResponse(job=new_job)

    return router
