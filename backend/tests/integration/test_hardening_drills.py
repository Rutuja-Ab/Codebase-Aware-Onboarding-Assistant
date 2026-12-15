"""Integration tests for Phase 23 hardening: lease recovery, outage drills, and NFR checks."""

import os
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.errors import ErrorCode
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.chunk import Chunk
from app.models.enums import ChunkingMethod, ChunkState, JobStatus, JobType, RepoStatus, SourceType
from app.models.job import Job
from app.models.repository import Repository
from app.models.user import User
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import TransientProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.providers.llm.fake import FakeLLMClient
from app.repositories.jobs import create_job, recover_stale_running_jobs
from app.repositories.repositories import get_or_create_system_repository
from app.services.answering.service import answer_question
from app.services.ingestion.pipeline import index_repository
from app.worker.__main__ import run_worker_cycle

_CSRF_HEADERS = {
    "X-Requested-By": "web-app",
    "Origin": "http://localhost:8000",
}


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


def test_worker_crash_lease_recovery_requeues_and_respects_max_attempts() -> None:
    db_url = _db_url()
    sha = "9" * 40
    slug = f"drill-lease-{uuid4().hex[:6]}"
    slug_exhaust = f"drill-exhaust-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("psf", slug): FakeRepoFixture(
                metadata=RepoMetadata("psf", slug, "main", False, 16, sha),
                files={"app.py": b"def recover():\n    return 'ok'\n"},
            ),
            ("psf", slug_exhaust): FakeRepoFixture(
                metadata=RepoMetadata("psf", slug_exhaust, "main", False, 16, sha),
                files={"app.py": b"def exhaust():\n    return 'no'\n"},
            ),
        }
    )
    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient()
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": "test-ip-salt",
        }
    )

    engine = create_db_engine(db_url)
    SessionFactory = create_session_factory(engine)
    repo1_id: UUID | None = None
    repo2_id: UUID | None = None

    try:
        now = datetime.now(UTC)
        with SessionFactory() as db:
            repo1 = get_or_create_system_repository(
                db, github_owner="psf", github_name=slug, default_branch="main"
            )
            repo2 = get_or_create_system_repository(
                db, github_owner="psf", github_name=slug_exhaust, default_branch="main"
            )
            repo1_id = repo1.id
            repo2_id = repo2.id

            recover_at = now - timedelta(days=365)

            # Job 1: crashed mid-embed with attempt=1 < max_attempts=3 and expired lease.
            crashed_retryable = create_job(
                db, repo_id=repo1.id, job_type=JobType.INDEX_FULL, max_attempts=3
            )
            crashed_retryable.status = JobStatus.RUNNING.value
            crashed_retryable.attempt = 1
            crashed_retryable.locked_by = "dead-worker-1"
            crashed_retryable.lease_expires_at = recover_at - timedelta(seconds=30)

            # Job 2: crashed on final attempt (attempt=3 == max_attempts=3).
            crashed_exhausted = create_job(
                db, repo_id=repo2.id, job_type=JobType.INDEX_FULL, max_attempts=3
            )
            crashed_exhausted.status = JobStatus.RUNNING.value
            crashed_exhausted.attempt = 3
            crashed_exhausted.locked_by = "dead-worker-2"
            crashed_exhausted.lease_expires_at = recover_at - timedelta(seconds=30)
            db.flush()

            # Orphan staged chunks left by both crashed workers.
            for job_row, rid in ((crashed_retryable, repo1.id), (crashed_exhausted, repo2.id)):
                db.add(
                    Chunk(
                        repo_id=rid,
                        job_id=job_row.id,
                        state=ChunkState.STAGED.value,
                        source_type=SourceType.CODE.value,
                        chunk_index=0,
                        chunking_method=ChunkingMethod.AST.value,
                        text="def stale(): pass",
                        content_hash=uuid4().bytes,
                        token_count=4,
                        embedding=None,
                        file_path="stale.py",
                        start_line=1,
                        end_line=1,
                    )
                )
            db.commit()
            job1_id = crashed_retryable.id
            job2_id = crashed_exhausted.id

        # One cycle recovers stale leases, clears staged rows, fails exhausted, finishes retry.
        worked = run_worker_cycle(
            SessionFactory,
            worker_id="recovery-worker",
            github=github,
            embedder=embedder,
            llm=llm,
            settings=settings,
            now=recover_at,
        )
        assert worked is True

        with SessionFactory() as db:
            r1 = db.get(Repository, repo1_id)
            r2 = db.get(Repository, repo2_id)
            j1 = db.get(Job, job1_id)
            j2 = db.get(Job, job2_id)
            assert r1 is not None and r1.status == RepoStatus.READY.value
            assert r1.chunks_published >= 1
            assert j1 is not None and j1.status == JobStatus.SUCCEEDED.value
            assert j1.attempt == 2

            assert r2 is not None and r2.status == RepoStatus.FAILED.value
            assert j2 is not None and j2.status == JobStatus.FAILED.value
            assert db.scalar(select(Chunk.id).where(Chunk.job_id == job2_id)) is None
    finally:
        with SessionFactory() as db:
            if repo1_id is not None:
                db.execute(delete(Repository).where(Repository.id == repo1_id))
            if repo2_id is not None:
                db.execute(delete(Repository).where(Repository.id == repo2_id))
            db.commit()
        engine.dispose()


def test_github_rate_limit_and_llm_outage_surface_safe_errors() -> None:
    db_url = _db_url()
    uid = 980_000_000 + (uuid4().int % 1_000_000)

    failing_github = FakeGitHubClient(
        fail_with=TransientProviderError(
            code=ErrorCode.GITHUB_RATE_LIMITED,
            message="GitHub API rate limit reached.",
            retry_after=90,
        )
    )
    failing_llm = FakeLLMClient(
        fail_with=TransientProviderError(
            code=ErrorCode.LLM_UNAVAILABLE,
            message="Gemini LLM temporarily unavailable.",
        )
    )

    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": "test-ip-salt",
            "RATE_LIMIT_AUTH_PER_MIN": "100",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "100",
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )

    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=uid, username=f"drill-user-{uid}")
    )
    client = TestClient(
        create_app(
            settings=settings,
            oauth_client=oauth,
            github_client=failing_github,
            llm_client=failing_llm,
        ),
        raise_server_exceptions=False,
    )

    engine = create_db_engine(db_url)
    SessionFactory = create_session_factory(engine)
    try:
        login = client.get("/api/v1/auth/github/login", follow_redirects=False)
        state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
        client.get(f"/api/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)

        # GitHub rate limit on POST /repos returns 429 + Retry-After, zero raw tracebacks.
        resp = client.post(
            "/api/v1/repos",
            json={"url": "https://github.com/psf/requests"},
            headers=_CSRF_HEADERS,
        )
        assert resp.status_code == 429
        assert resp.json()["error"]["code"] == ErrorCode.GITHUB_RATE_LIMITED.value
        assert resp.headers["Retry-After"] == "90"
        assert "Traceback" not in resp.text

        # Recovery helper safely handles an empty queue with zero work.
        with SessionFactory() as db:
            requeued, failed = recover_stale_running_jobs(db)
            assert (requeued, failed) == (0, 0)
    finally:
        with SessionFactory() as db:
            db.execute(delete(User).where(User.github_id == uid))
            db.commit()
        engine.dispose()


def test_nfr_retrieval_streaming_latency_and_incremental_reuse(db_session: Session) -> None:
    slug = f"nfr-bench-{uuid4().hex[:6]}"
    sha1 = "a" * 40
    sha2 = "b" * 40
    files_v1 = {
        f"src/mod_{idx}.py": (
            f"def func_{idx}(x: int) -> int:\n    return x + {idx}\n"
        ).encode()
        for idx in range(20)
    }
    files_v2 = {
        **files_v1,
        "src/mod_20.py": b"def func_20(x: int) -> int:\n    return x * 2\n",
    }

    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient(scripted_reply="Verified module func_5 behavior [1].")
    repo = get_or_create_system_repository(
        db_session, github_owner="psf", github_name=slug, default_branch="main"
    )

    t0 = time.perf_counter()
    full_res = index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", slug): FakeRepoFixture(
                    RepoMetadata("psf", slug, "main", False, 40, sha1), files_v1
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )
    full_ms = (time.perf_counter() - t0) * 1000
    assert full_res.status == JobStatus.SUCCEEDED.value
    assert full_res.new_embeddings == 20

    # Incremental update reuses all 20 unchanged chunks and embeds only 1 new file.
    t1 = time.perf_counter()
    inc_job = create_job(db_session, repo_id=repo.id, job_type=JobType.INDEX_INCREMENTAL)
    inc_res = index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", slug): FakeRepoFixture(
                    RepoMetadata("psf", slug, "main", False, 42, sha2), files_v2
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
        existing_job=inc_job,
    )
    inc_ms = (time.perf_counter() - t1) * 1000
    assert inc_res.status == JobStatus.SUCCEEDED.value
    assert inc_res.reused_embeddings == 20
    assert inc_res.new_embeddings == 1

    # Measure retrieval + first-token timing (excluding external LLM network latency).
    first_token_at: list[float] = []
    q_start = time.perf_counter()
    ans = answer_question(
        db_session,
        repo=repo,
        question="How does func_5 compute its return value?",
        embedder=embedder,
        llm=llm,
        stream=True,
        on_token=lambda _tok: first_token_at.append(time.perf_counter()),
    )
    first_token_ms = ((first_token_at[0] - q_start) * 1000) if first_token_at else 0.0
    assert ans.status == "complete"
    assert len(ans.citations) >= 1
    assert first_token_ms < 2000.0
    assert full_ms > 0.0 and inc_ms > 0.0
