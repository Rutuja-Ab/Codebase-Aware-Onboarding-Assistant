"""Integration tests for Phase 19 incremental re-index, cooldown, equivalence, and safety."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.errors import ErrorCode
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.chunk import Chunk
from app.models.enums import ChunkState, JobStatus, JobType, RepoStatus
from app.models.job import Job
from app.models.repository import Repository
from app.models.user import User
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import PermanentProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.repositories.jobs import create_job
from app.repositories.repositories import (
    get_or_create_system_repository,
    get_sample_repository,
)
from app.services.ingestion.pipeline import index_repository, process_next_queued_job
from app.services.retrieval.service import retrieve_context

_CSRF_HEADERS = {
    "X-Requested-By": "web-app",
    "Origin": "http://localhost:8000",
}


class CountingGitHubClient(FakeGitHubClient):
    """FakeGitHubClient recording download_archive calls to verify SHA short-circuits."""

    def __init__(self, repos: dict[tuple[str, str], FakeRepoFixture]) -> None:
        super().__init__(repos)
        self.download_calls: int = 0

    def download_archive(
        self,
        *,
        owner: str,
        name: str,
        sha: str,
        dest_path: Path,
    ) -> Path:
        self.download_calls += 1
        return super().download_archive(
            owner=owner,
            name=name,
            sha=sha,
            dest_path=dest_path,
        )


class FailingEmbeddingClient(FakeEmbeddingClient):
    """Embedding client that fails with a deterministic provider error."""

    def embed_texts(self, texts: list[str] | tuple[str, ...]) -> list[list[float]]:  # type: ignore[override]
        raise PermanentProviderError(
            code=ErrorCode.EMBEDDING_UNAVAILABLE,
            message="Simulated embedding API failure during re-index.",
        )


def _db_url() -> str:
    direct = os.environ.get("DATABASE_URL")
    if direct:
        return direct
    env_file = resolve_default_env_file()
    if env_file is not None:
        val = parse_env_file(env_file).get("DATABASE_URL")
        if val:
            return val
    raise RuntimeError("DATABASE_URL must be configured")


def _sign_in_client(
    *,
    db_url: str,
    github_id: int,
    github: FakeGitHubClient,
    reindex_cooldown_minutes: int = 60,
) -> TestClient:
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": "test-ip-salt",
            "REINDEX_COOLDOWN_MINUTES": str(reindex_cooldown_minutes),
            "RATE_LIMIT_AUTH_PER_MIN": "100",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "100",
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )
    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=github_id, username=f"reindex-user-{github_id}")
    )
    client = TestClient(
        create_app(settings=settings, oauth_client=oauth, github_client=github),
        raise_server_exceptions=False,
    )
    login = client.get("/api/v1/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    client.get(f"/api/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)
    return client


def test_reindex_api_auth_preconditions_cooldown_and_unchanged_sha_short_circuit() -> None:
    db_url = _db_url()
    sha1 = "a" * 40
    uid_a = 960_000_000 + (uuid4().int % 1_000_000)
    uid_b = 961_000_000 + (uuid4().int % 1_000_000)
    slug = f"reindex-repo-{uuid4().hex[:6]}"

    github = CountingGitHubClient(
        {
            ("pallets", slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug, "main", False, 64, sha1),
                files={
                    "src/app.py": b"def greet(name):\n    return f'hi {name}'\n",
                },
            ),
        }
    )
    client_a = _sign_in_client(db_url=db_url, github_id=uid_a, github=github)
    client_b = _sign_in_client(db_url=db_url, github_id=uid_b, github=github)
    anon_client = TestClient(
        create_app(
            settings=load_settings(
                env={
                    "APP_ENV": "test",
                    "APP_BASE_URL": "http://localhost:8000",
                    "DATABASE_URL": db_url,
                    "SESSION_SECRET": "test-session-secret",
                    "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
                    "IP_HASH_SALT": "test-ip-salt",
                }
            ),
            github_client=github,
        ),
        raise_server_exceptions=False,
    )

    engine = create_db_engine(db_url)
    SessionFactory = create_session_factory(engine)
    repo_id: str | None = None

    try:
        created = client_a.post(
            "/api/v1/repos",
            json={"url": f"https://github.com/pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        repo_id = created.json()["repo"]["id"]
        initial_job_id = UUID(created.json()["job"]["id"])

        # Auth & CSRF gates
        assert (
            anon_client.post(
                f"/api/v1/repos/{repo_id}/reindex", headers=_CSRF_HEADERS
            ).status_code
            == 401
        )
        assert client_a.post(f"/api/v1/repos/{repo_id}/reindex").status_code == 403
        assert (
            client_b.post(f"/api/v1/repos/{repo_id}/reindex", headers=_CSRF_HEADERS).status_code
            == 404
        )

        # Sample repo cannot be mutated via /reindex (returns 404).
        with SessionFactory() as db:
            sample = get_sample_repository(db)
            if sample is not None:
                assert (
                    client_a.post(
                        f"/api/v1/repos/{sample.id}/reindex", headers=_CSRF_HEADERS
                    ).status_code
                    == 404
                )

        # Repo is still queued -> 409 repo_not_ready
        not_ready = client_a.post(f"/api/v1/repos/{repo_id}/reindex", headers=_CSRF_HEADERS)
        assert not_ready.status_code == 409
        assert not_ready.json()["error"]["code"] == ErrorCode.REPO_NOT_READY.value

        # Run initial indexing worker
        embedder = FakeEmbeddingClient()
        res1 = process_next_queued_job(
            SessionFactory,
            worker_id="reindex-test-worker",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
        )
        assert res1 is not None and res1.status == JobStatus.SUCCEEDED.value
        assert github.download_calls == 1

        # Immediately triggering reindex hits cooldown -> 429 + Retry-After header
        cooled = client_a.post(f"/api/v1/repos/{repo_id}/reindex", headers=_CSRF_HEADERS)
        assert cooled.status_code == 429
        assert cooled.json()["error"]["code"] == ErrorCode.REINDEX_COOLDOWN.value
        assert int(cooled.headers["Retry-After"]) >= 1

        # Backdate initial job beyond the 60-minute cooldown
        with SessionFactory() as db:
            db.execute(
                update(Job)
                .where(Job.id == initial_job_id)
                .values(created_at=datetime.now(UTC) - timedelta(hours=2))
            )
            db.commit()

        # Reindex succeeds with 202 and Location header
        queued = client_a.post(f"/api/v1/repos/{repo_id}/reindex", headers=_CSRF_HEADERS)
        assert queued.status_code == 202
        re_job = queued.json()["job"]
        assert re_job["type"] == JobType.INDEX_INCREMENTAL.value
        assert re_job["status"] == JobStatus.QUEUED.value
        assert queued.headers["Location"] == f"/api/v1/jobs/{re_job['id']}"

        # Repo remains ready while incremental job is queued, and can_reindex is False
        detail = client_a.get(f"/api/v1/repos/{repo_id}")
        assert detail.status_code == 200
        assert detail.json()["status"] == RepoStatus.READY.value
        assert detail.json()["capabilities"]["can_reindex"] is False

        # Concurrent reindex while job is active -> 409 job_in_progress
        in_prog = client_a.post(f"/api/v1/repos/{repo_id}/reindex", headers=_CSRF_HEADERS)
        assert in_prog.status_code == 409
        assert in_prog.json()["error"]["code"] == ErrorCode.JOB_IN_PROGRESS.value

        # Worker sees same head_sha -> short-circuits without archive download or embedder calls
        embedder.embedded_batches.clear()
        github.download_calls = 0
        res2 = process_next_queued_job(
            SessionFactory,
            worker_id="reindex-test-worker",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
        )
        assert res2 is not None
        assert res2.status == JobStatus.SUCCEEDED.value
        assert res2.indexed_sha == sha1
        assert res2.new_embeddings == 0
        assert github.download_calls == 0
        assert embedder.embedded_batches == []

        after_detail = client_a.get(f"/api/v1/repos/{repo_id}")
        assert after_detail.status_code == 200
        assert after_detail.json()["status"] == RepoStatus.READY.value
        assert after_detail.json()["indexed_sha"] == sha1
        assert after_detail.json()["counts"]["chunks"] == res1.chunks_total
    finally:
        with SessionFactory() as db:
            if repo_id is not None:
                db.execute(delete(Repository).where(Repository.id == UUID(repo_id)))
            db.execute(delete(User).where(User.github_id.in_([uid_a, uid_b])))
            db.commit()
        engine.dispose()


def _normalized_chunk_rows(session: Session, repo_id: UUID) -> list[tuple]:
    chunks = list(
        session.scalars(
            select(Chunk).where(
                Chunk.repo_id == repo_id,
                Chunk.state == ChunkState.PUBLISHED.value,
            )
        ).all()
    )
    rows = [
        (
            c.source_type,
            c.chunking_method,
            c.file_path,
            c.start_line,
            c.end_line,
            c.symbol_name,
            c.qualified_symbol_name,
            bytes(c.content_hash),
            c.token_count,
            c.text,
            list(c.embedding) if c.embedding is not None else None,
        )
        for c in chunks
    ]
    rows.sort(key=lambda r: (r[2] or "", r[3] or 0, r[4] or 0, r[5] or "", r[9]))
    return rows


def test_incremental_reindex_matches_full_index_and_failure_keeps_ready_index(
    db_session: Session,
) -> None:
    sha1 = "b" * 40
    sha2 = "c" * 40
    sha3 = "d" * 40
    owner = "psf"
    name_inc = f"equiv-inc-{uuid4().hex[:6]}"
    name_full = f"equiv-full-{uuid4().hex[:6]}"

    files_v1 = {
        "stable.py": b"def stable_helper():\n    return 42\n",
        "changing.py": b"def transform(x):\n    return x + 1\n",
        "removed.py": b"def obsolete_func():\n    return 'gone'\n",
    }
    files_v2 = {
        "stable.py": b"def stable_helper():\n    return 42\n",
        "changing.py": b"def transform(x):\n    return x * 10\n",
        "added.py": b"def brand_new():\n    return 'hello'\n",
    }

    embedder = FakeEmbeddingClient()
    repo_inc = get_or_create_system_repository(
        db_session,
        github_owner=owner,
        github_name=name_inc,
        default_branch="main",
    )

    # 1. Initial full index at v1
    res_v1 = index_repository(
        db_session,
        repo=repo_inc,
        github=FakeGitHubClient(
            {
                (owner, name_inc): FakeRepoFixture(
                    RepoMetadata(owner, name_inc, "main", False, 20, sha1), files_v1
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )
    assert res_v1.status == JobStatus.SUCCEEDED.value
    assert res_v1.chunks_total == 3

    # 2. Incremental re-index to v2 (stable reused, changing + added embedded, removed deleted)
    embedder.embedded_batches.clear()
    inc_job = create_job(db_session, repo_id=repo_inc.id, job_type=JobType.INDEX_INCREMENTAL)
    res_v2 = index_repository(
        db_session,
        repo=repo_inc,
        github=FakeGitHubClient(
            {
                (owner, name_inc): FakeRepoFixture(
                    RepoMetadata(owner, name_inc, "main", False, 20, sha2), files_v2
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
        existing_job=inc_job,
    )
    assert res_v2.status == JobStatus.SUCCEEDED.value
    assert res_v2.indexed_sha == sha2
    assert res_v2.reused_embeddings == 1
    assert res_v2.new_embeddings == 2
    assert sum(len(batch) for batch in embedder.embedded_batches) == 2

    db_session.refresh(repo_inc)
    assert repo_inc.status == RepoStatus.READY.value
    assert repo_inc.indexed_sha == sha2
    assert repo_inc.files_indexed == 3
    assert repo_inc.chunks_published == 3

    # 3. Fresh full index directly at v2 and verify 100% equivalence (FR-7.1)
    repo_full = get_or_create_system_repository(
        db_session,
        github_owner=owner,
        github_name=name_full,
        default_branch="main",
    )
    res_full = index_repository(
        db_session,
        repo=repo_full,
        github=FakeGitHubClient(
            {
                (owner, name_full): FakeRepoFixture(
                    RepoMetadata(owner, name_full, "main", False, 20, sha2), files_v2
                )
            }
        ),
        embedder=FakeEmbeddingClient(),
        embedding_model="gemini-embedding-001",
    )
    assert res_full.status == JobStatus.SUCCEEDED.value

    inc_rows = _normalized_chunk_rows(db_session, repo_inc.id)
    full_rows = _normalized_chunk_rows(db_session, repo_full.id)
    assert inc_rows == full_rows
    assert all(row[2] != "removed.py" for row in inc_rows)

    # 4. Failed incremental re-index keeps repo READY & sha2 chunks queryable (FR-7.3, DB §3.4)
    failing_job = create_job(db_session, repo_id=repo_inc.id, job_type=JobType.INDEX_INCREMENTAL)
    failed = index_repository(
        db_session,
        repo=repo_inc,
        github=FakeGitHubClient(
            {
                (owner, name_inc): FakeRepoFixture(
                    RepoMetadata(owner, name_inc, "main", False, 20, sha3),
                    {"new_only.py": b"def broken():\n    return 0\n"},
                )
            }
        ),
        embedder=FailingEmbeddingClient(),
        embedding_model="gemini-embedding-001",
        existing_job=failing_job,
    )
    assert failed.status == JobStatus.FAILED.value
    assert failed.error_code == ErrorCode.EMBEDDING_UNAVAILABLE.value

    db_session.refresh(repo_inc)
    assert repo_inc.status == RepoStatus.READY.value
    assert repo_inc.indexed_sha == sha2
    assert repo_inc.error_summary is None
    assert _normalized_chunk_rows(db_session, repo_inc.id) == full_rows

    staged_leftovers = list(
        db_session.scalars(
            select(Chunk).where(
                Chunk.repo_id == repo_inc.id,
                Chunk.state == ChunkState.STAGED.value,
            )
        ).all()
    )
    assert staged_leftovers == []

    # Retrieval still works cleanly against the preserved sha2 index
    retrieval = retrieve_context(
        db_session,
        repo_id=repo_inc.id,
        query="Where is brand_new defined?",
        embedder=FakeEmbeddingClient(),
    )
    assert any(item.chunk.file_path == "added.py" for item in retrieval.items)
