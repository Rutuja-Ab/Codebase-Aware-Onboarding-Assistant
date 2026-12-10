
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Chunk, Job, Repository, User


def test_one_active_job_per_repo(db_session: Session) -> None:
    user = User(github_id=1001, username="alice")
    db_session.add(user)
    db_session.flush()

    repo = Repository(
        owner_user_id=user.id,
        github_owner="psf",
        github_name="requests",
        default_branch="main",
        status="queued",
    )
    db_session.add(repo)
    db_session.flush()

    first_job = Job(
        repo_id=repo.id,
        type="index_full",
        status="queued",
        max_attempts=3,
    )
    db_session.add(first_job)
    db_session.flush()

    # A second active job for the same repository must fail.
    second_job = Job(
        repo_id=repo.id,
        type="index_full",
        status="running",
        max_attempts=3,
    )

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(second_job)
            db_session.flush()

    # Once the first job is completed, another active job is allowed.
    first_job.status = "succeeded"
    db_session.flush()

    new_job = Job(
        repo_id=repo.id,
        type="index_full",
        status="queued",
        max_attempts=3,
    )
    db_session.add(new_job)
    db_session.flush()


def test_published_chunk_requires_embedding(db_session: Session) -> None:
    user = User(github_id=1001, username="alice")
    db_session.add(user)
    db_session.flush()

    repo = Repository(
        owner_user_id=user.id,
        github_owner="psf",
        github_name="requests",
        default_branch="main",
        status="queued",
    )
    db_session.add(repo)
    db_session.flush()

    chunk = Chunk(
        repo_id=repo.id,
        job_id=None,
        state="published",
        source_type="code",
        chunking_method="ast",
        text="def f(): pass",
        content_hash=b"hash",
        token_count=3,
        file_path="a.py",
        start_line=1,
        end_line=1,
        embedding=None,
    )

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(chunk)
            db_session.flush()


def test_sample_repository_cannot_have_owner(db_session: Session) -> None:
    user = User(github_id=1001, username="alice")
    db_session.add(user)
    db_session.flush()

    repo = Repository(
        owner_user_id=user.id,
        github_owner="psf",
        github_name="requests",
        default_branch="main",
        status="queued",
        is_sample=True,
    )

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(repo)
            db_session.flush()
