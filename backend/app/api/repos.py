"""Repository and sample endpoints under /api/v1 (API §4.2, §4.3, §7.1-7.3, §7.8)."""

import uuid

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import (
    get_caller_identity,
    get_db_session,
    get_github_client_for_caller,
    get_settings,
)
from app.core.config import Settings
from app.schemas.conversations import StarterQuestionsResponse
from app.schemas.repos import (
    CreateRepoRequest,
    CreateRepoResponse,
    FileChunksResponse,
    JobResponse,
    RepoFilesResponse,
    RepoListResponse,
    RepositorySummary,
    SampleRepoResponse,
)
from app.services.auth.identity import CallerIdentity
from app.services.repos.inspector import get_repo_file_chunks, list_repo_files
from app.services.repos.service import (
    create_user_repository,
    delete_user_repository,
    get_repo_detail,
    get_sample_repo_detail,
    list_user_repositories,
    trigger_reindex,
)
from app.services.repos.starter_questions import build_starter_questions


def build_repos_router() -> APIRouter:
    """Create the /api/v1/sample and /api/v1/repos router."""
    router = APIRouter(prefix="/api/v1", tags=["repositories"])

    @router.get("/sample", response_model=SampleRepoResponse)
    def read_sample_repo(db: Session = Depends(get_db_session)) -> SampleRepoResponse:
        return get_sample_repo_detail(db)

    @router.post(
        "/repos",
        response_model=CreateRepoResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def create_repo(
        payload: CreateRepoRequest,
        request: Request,
        response: Response,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
        settings: Settings = Depends(get_settings),
    ) -> CreateRepoResponse:
        github = get_github_client_for_caller(request, caller=caller, db=db, settings=settings)
        try:
            created = create_user_repository(
                db,
                caller=caller,
                raw_url=payload.url,
                github=github,
                max_repos_per_user=settings.max_repos_per_user,
                max_source_mb=settings.max_source_mb,
            )
            db.commit()
            response.headers["Location"] = f"/api/v1/jobs/{created.job.id}"
            return created
        finally:
            close_fn = getattr(github, "close", None)
            if callable(close_fn) and getattr(request.app.state, "github_client", None) is None:
                close_fn()

    @router.get("/repos", response_model=RepoListResponse)
    def list_repos(
        limit: int = Query(default=20, ge=1, le=100),
        cursor: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> RepoListResponse:
        return list_user_repositories(db, caller=caller, limit=limit, cursor=cursor)

    @router.get("/repos/{repo_id}", response_model=RepositorySummary)
    def read_repo_detail(
        repo_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> RepositorySummary:
        return get_repo_detail(db, caller=caller, repo_id=repo_id)

    @router.delete("/repos/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
    def remove_repo(
        repo_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> Response:
        delete_user_repository(db, caller=caller, repo_id=repo_id)
        db.commit()
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @router.post(
        "/repos/{repo_id}/reindex",
        response_model=JobResponse,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def reindex_repo(
        repo_id: uuid.UUID,
        response: Response,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
        settings: Settings = Depends(get_settings),
    ) -> JobResponse:
        queued = trigger_reindex(
            db,
            caller=caller,
            repo_id=repo_id,
            reindex_cooldown_minutes=settings.reindex_cooldown_minutes,
        )
        db.commit()
        response.headers["Location"] = f"/api/v1/jobs/{queued.job.id}"
        return queued

    @router.get("/repos/{repo_id}/starter-questions", response_model=StarterQuestionsResponse)
    def read_starter_questions(
        repo_id: uuid.UUID,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> StarterQuestionsResponse:
        return StarterQuestionsResponse(
            items=build_starter_questions(db, repo_id=repo_id, caller=caller)
        )

    @router.get("/repos/{repo_id}/files", response_model=RepoFilesResponse)
    def read_repo_files(
        repo_id: uuid.UUID,
        path_prefix: str | None = Query(default=None, max_length=500),
        language: str | None = Query(default=None, max_length=50),
        method: Literal["ast", "fallback", "heading", "mixed"] | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=100),
        cursor: str | None = Query(default=None),
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> RepoFilesResponse:
        return list_repo_files(
            db,
            caller=caller,
            repo_id=repo_id,
            path_prefix=path_prefix,
            language=language,
            method=method,
            limit=limit,
            cursor=cursor,
        )

    @router.get("/repos/{repo_id}/files/chunks", response_model=FileChunksResponse)
    def read_repo_file_chunks(
        repo_id: uuid.UUID,
        path: str = Query(..., min_length=1, max_length=500),
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> FileChunksResponse:
        return get_repo_file_chunks(
            db,
            caller=caller,
            repo_id=repo_id,
            path=path,
        )

    return router
