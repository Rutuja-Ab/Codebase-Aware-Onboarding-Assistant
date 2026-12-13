"""Integration tests for server-side authorization."""

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, UnauthenticatedError
from app.models import Chunk, Job, Repository, User
from app.repositories.chunks import get_published_chunk_for_caller
from app.repositories.repositories import get_sample_repository
from app.services.auth.identity import (
    CallerIdentity,
    authorize_job_owner,
    authorize_repo_owner,
    authorize_repo_read,
)


def create_user(session: Session, username: str) -> User:
    user = User(
        github_id=uuid4().int % 1_000_000_000 + 1,
        username=username,
    )
    session.add(user)
    session.flush()
    return user


def create_repo(
    session: Session,
    *,
    owner_user_id,
    is_sample: bool = False,
) -> Repository:
    if is_sample:
        existing_sample = get_sample_repository(session)
        if existing_sample is not None:
            return existing_sample

    repo = Repository(
        github_owner="psf",
        github_name=f"requests-{uuid4().hex[:8]}",
        default_branch="main",
        status="ready",
        indexed_sha="a" * 40,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
        owner_user_id=owner_user_id,
        is_sample=is_sample,
    )
    session.add(repo)
    session.flush()
    return repo


def create_job(session: Session, repo: Repository) -> Job:
    job = Job(
        repo_id=repo.id,
        type="index_full",
        max_attempts=3,
        status="queued",
    )
    session.add(job)
    session.flush()
    return job


def create_published_chunk(session: Session, repo: Repository) -> Chunk:
    chunk = Chunk(
        repo_id=repo.id,
        job_id=None,
        state="published",
        source_type="code",
        chunking_method="ast",
        text="def example(): pass",
        content_hash=uuid4().bytes,
        token_count=3,
        file_path=f"example_{uuid4().hex[:6]}.py",
        start_line=1,
        end_line=1,
        embedding=[0.1] * 768,
    )
    session.add(chunk)
    session.flush()
    return chunk


def test_user_b_cannot_access_user_a_resources(db_session: Session) -> None:
    user_a = create_user(db_session, "alice")
    user_b = create_user(db_session, "bob")

    repo = create_repo(db_session, owner_user_id=user_a.id)
    job = create_job(db_session, repo)
    chunk = create_published_chunk(db_session, repo)

    caller_b = CallerIdentity(user_id=user_b.id)

    # Reading another user's repository returns 404.
    with pytest.raises(NotFoundError):
        authorize_repo_read(
            db_session,
            repo_id=repo.id,
            caller=caller_b,
        )

    # Writing to another user's repository returns 404.
    with pytest.raises(NotFoundError):
        authorize_repo_owner(
            db_session,
            repo_id=repo.id,
            caller=caller_b,
        )

    # Accessing another user's job returns 404.
    with pytest.raises(NotFoundError):
        authorize_job_owner(
            db_session,
            job_id=job.id,
            caller=caller_b,
        )

    # A chunk is inaccessible when its parent repository is inaccessible.
    result = get_published_chunk_for_caller(
        db_session,
        chunk_id=chunk.id,
        caller_user_id=user_b.id,
    )
    assert result is None


def test_anonymous_caller_can_read_sample_repo_and_chunk(
    db_session: Session,
) -> None:
    sample_repo = create_repo(
        db_session,
        owner_user_id=None,
        is_sample=True,
    )
    chunk = create_published_chunk(db_session, sample_repo)

    anonymous = CallerIdentity()

    # Anonymous users cannot perform owner-only operations.
    with pytest.raises(UnauthenticatedError):
        authorize_repo_owner(
            db_session,
            repo_id=sample_repo.id,
            caller=anonymous,
        )

    # Anonymous users can read the sample repository.
    result = authorize_repo_read(
        db_session,
        repo_id=sample_repo.id,
        caller=anonymous,
    )
    assert result.id == sample_repo.id

    # Anonymous users can read published chunks of the sample repository.
    result_chunk = get_published_chunk_for_caller(
        db_session,
        chunk_id=chunk.id,
        caller_user_id=None,
    )
    assert result_chunk is not None
    assert result_chunk.id == chunk.id


def test_user_cannot_write_to_sample_repo(db_session: Session) -> None:
    user = create_user(db_session, "charlie")
    sample_repo = create_repo(
        db_session,
        owner_user_id=None,
        is_sample=True,
    )

    caller = CallerIdentity(user_id=user.id)

    with pytest.raises(NotFoundError):
        authorize_repo_owner(
            db_session,
            repo_id=sample_repo.id,
            caller=caller,
        )
