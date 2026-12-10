"""Integration tests for lean job stage execution and owner-scoped job lookups."""

from pathlib import Path

from sqlalchemy.orm import Session

from app.core.errors import ErrorCode
from app.models.enums import JobStage, JobStatus, JobType
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import PermanentProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.repositories.jobs import create_job, get_job_for_owner
from app.repositories.repositories import create_repository
from app.repositories.users import upsert_user
from app.worker.runner import run_job_stages


def test_job_runner_executes_stages_with_fakes_and_succeeds(
    db_session: Session,
    tmp_path: Path,
) -> None:
    owner = upsert_user(db_session, github_id=2001, username="owner")
    other = upsert_user(db_session, github_id=2002, username="other")
    repo = create_repository(
        db_session,
        owner_user_id=owner.id,
        github_owner="psf",
        github_name="requests",
        default_branch="main",
    )
    job = create_job(
        db_session,
        repo_id=repo.id,
        job_type=JobType.INDEX_FULL,
        target_sha="a" * 40,
    )

    github = FakeGitHubClient(
        {
            ("psf", "requests"): FakeRepoFixture(
                metadata=RepoMetadata(
                    owner="psf",
                    name="requests",
                    default_branch="main",
                    is_private=False,
                    size_kb=50,
                    head_sha="a" * 40,
                ),
                files={"app.py": b"def run(): return 1\n"},
            )
        }
    )
    embeddings = FakeEmbeddingClient()
    vectors: list[list[float]] = []

    result = run_job_stages(
        db_session,
        job=job,
        stages=[
            (
                JobStage.FETCH,
                lambda: github.download_archive(
                    owner="psf",
                    name="requests",
                    sha="a" * 40,
                    dest_path=tmp_path / "archive.tar.gz",
                ),
            ),
            (JobStage.CHUNK, lambda: None),
            (
                JobStage.EMBED,
                lambda: vectors.extend(embeddings.embed_texts(["def run(): return 1"])),
            ),
            (JobStage.PUBLISH, lambda: None),
        ],
    )

    assert result.status == JobStatus.SUCCEEDED.value
    assert result.stage == JobStage.PUBLISH.value
    assert result.started_at is not None
    assert result.finished_at is not None
    assert len(vectors) == 1 and len(vectors[0]) == 768

    assert get_job_for_owner(db_session, job_id=job.id, caller_user_id=owner.id) is not None
    assert get_job_for_owner(db_session, job_id=job.id, caller_user_id=other.id) is None


def test_job_runner_marks_job_failed_on_provider_error(db_session: Session) -> None:
    owner = upsert_user(db_session, github_id=2003, username="owner2")
    repo = create_repository(
        db_session,
        owner_user_id=owner.id,
        github_owner="acme",
        github_name="private-repo",
        default_branch="main",
    )
    job = create_job(
        db_session,
        repo_id=repo.id,
        job_type=JobType.INDEX_FULL,
    )

    def _failing_fetch() -> None:
        raise PermanentProviderError(
            code=ErrorCode.REPO_NOT_PUBLIC,
            message="Repository acme/private-repo is private.",
        )

    result = run_job_stages(
        db_session,
        job=job,
        stages=[
            (JobStage.FETCH, _failing_fetch),
            (JobStage.CHUNK, lambda: None),
        ],
    )

    assert result.status == JobStatus.FAILED.value
    assert result.stage == JobStage.FETCH.value
    assert result.error_code == ErrorCode.REPO_NOT_PUBLIC.value
    assert result.error_detail == "Repository acme/private-repo is private."
    assert result.finished_at is not None
