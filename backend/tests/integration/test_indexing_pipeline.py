"""Integration tests for Phase 6 indexing pipeline, hash reuse, and atomic publish."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.chunk import Chunk
from app.models.enums import ChunkingStrategy, ChunkState, JobStatus, RepoStatus
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.repositories.repositories import get_or_create_system_repository
from app.services.ingestion import pipeline as pipeline_module
from app.services.ingestion.pipeline import index_repository


def test_pipeline_indexes_repo_and_publishes_chunks_atomically(db_session: Session) -> None:
    sha = "1" * 40
    github = FakeGitHubClient(
        {
            ("psf", "demo"): FakeRepoFixture(
                metadata=RepoMetadata("psf", "demo", "main", False, 20, sha),
                files={
                    "README.md": b"# Demo\nHow it works.\n",
                    "app.py": b"def greet():\n    return 'hi'\n",
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()
    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name="demo",
        default_branch="main",
        chunking_strategy=ChunkingStrategy.AST,
    )

    result = index_repository(
        db_session,
        repo=repo,
        github=github,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )

    assert result.status == JobStatus.SUCCEEDED.value
    assert result.files_indexed == 2
    assert result.chunks_total >= 2
    assert result.new_embeddings == result.chunks_total
    assert result.reused_embeddings == 0

    db_session.refresh(repo)
    assert repo.status == RepoStatus.READY.value
    assert repo.indexed_sha == sha
    assert repo.files_indexed == 2
    assert repo.chunks_published == result.chunks_total
    assert repo.embedding_model == "gemini-embedding-001"
    assert repo.embedding_dim == 768

    published = list(
        db_session.scalars(select(Chunk).where(Chunk.repo_id == repo.id)).all()
    )
    assert len(published) == result.chunks_total
    assert all(c.state == ChunkState.PUBLISHED.value and c.job_id is None for c in published)


def test_pipeline_reuses_embeddings_by_content_hash_on_second_run(db_session: Session) -> None:
    sha1 = "2" * 40
    sha2 = "3" * 40
    github1 = FakeGitHubClient(
        {
            ("psf", "reuse"): FakeRepoFixture(
                metadata=RepoMetadata("psf", "reuse", "main", False, 20, sha1),
                files={
                    "stable.py": b"def stable():\n    return 1\n",
                    "changing.py": b"def changing():\n    return 'v1'\n",
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()
    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name="reuse",
        default_branch="main",
    )

    first = index_repository(
        db_session,
        repo=repo,
        github=github1,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )
    assert first.status == JobStatus.SUCCEEDED.value

    github2 = FakeGitHubClient(
        {
            ("psf", "reuse"): FakeRepoFixture(
                metadata=RepoMetadata("psf", "reuse", "main", False, 20, sha2),
                files={
                    "stable.py": b"def stable():\n    return 1\n",
                    "changing.py": b"def changing():\n    return 'v2'\n",
                },
            )
        }
    )
    embedder.embedded_batches.clear()
    second = index_repository(
        db_session,
        repo=repo,
        github=github2,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )

    assert second.status == JobStatus.SUCCEEDED.value
    assert second.reused_embeddings == 1
    assert second.new_embeddings == 1
    assert sum(len(batch) for batch in embedder.embedded_batches) == 1

    db_session.refresh(repo)
    assert repo.indexed_sha == sha2
    assert repo.chunks_published == 2


def test_pipeline_crash_before_publish_leaves_previous_index_intact(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sha1 = "4" * 40
    sha2 = "5" * 40
    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name="atomic",
        default_branch="main",
    )
    embedder = FakeEmbeddingClient()
    first = index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", "atomic"): FakeRepoFixture(
                    metadata=RepoMetadata("psf", "atomic", "main", False, 10, sha1),
                    files={"app.py": b"def v1():\n    return 1\n"},
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )
    assert first.status == JobStatus.SUCCEEDED.value

    def _crashing_publish(session: Session, **kwargs: object) -> int:
        # Even if a crash happens mid-publish after deleting old chunks, savepoint rolls back.
        session.query(Chunk).filter(Chunk.repo_id == kwargs["repo_id"]).delete()
        raise RuntimeError("simulated crash during publish")

    monkeypatch.setattr(pipeline_module, "publish_staged_chunks", _crashing_publish)

    failed = index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", "atomic"): FakeRepoFixture(
                    metadata=RepoMetadata("psf", "atomic", "main", False, 10, sha2),
                    files={"app.py": b"def v2():\n    return 2\n"},
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )

    assert failed.status == JobStatus.FAILED.value
    db_session.refresh(repo)
    assert repo.status == RepoStatus.READY.value
    assert repo.indexed_sha == sha1

    remaining_published = db_session.scalar(
        select(func.count(Chunk.id)).where(
            Chunk.repo_id == repo.id,
            Chunk.state == ChunkState.PUBLISHED.value,
        )
    )
    remaining_staged = db_session.scalar(
        select(func.count(Chunk.id)).where(
            Chunk.repo_id == repo.id,
            Chunk.state == ChunkState.STAGED.value,
        )
    )
    assert remaining_published == 1
    assert remaining_staged == 0


def test_pipeline_dimension_mismatch_fails_without_marking_repo_ready(
    db_session: Session,
) -> None:
    class _BadDimEmbedder:
        @property
        def dimension(self) -> int:
            return 768

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[0.1, 0.2] for _ in texts]

        def embed_query(self, text: str) -> list[float]:
            return [0.1, 0.2]

    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name="baddim",
        default_branch="main",
    )
    result = index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", "baddim"): FakeRepoFixture(
                    metadata=RepoMetadata("psf", "baddim", "main", False, 10, "6" * 40),
                    files={"app.py": b"def f(): return 1\n"},
                )
            }
        ),
        embedder=_BadDimEmbedder(),  # type: ignore[arg-type]
        embedding_model="gemini-embedding-001",
    )

    assert result.status == JobStatus.FAILED.value
    db_session.refresh(repo)
    assert repo.status == RepoStatus.FAILED.value
    assert repo.indexed_sha is None
