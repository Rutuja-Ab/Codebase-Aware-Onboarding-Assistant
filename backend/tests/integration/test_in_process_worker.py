"""Integration tests for optional in-process worker lifecycle, wakeups, and lease recovery."""

import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.enums import JobStage, JobStatus, JobType, RepoStatus
from app.models.job import Job
from app.models.repository import Repository
from app.models.user import User
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.providers.llm.fake import FakeLLMClient
from app.worker.__main__ import InProcessWorker, compute_idle_backoff_seconds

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


def _wait_until(predicate: Callable[[], bool], *, timeout_seconds: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for in-process worker condition")


def test_idle_backoff_scales_exponentially_with_cap() -> None:
    delays = [
        compute_idle_backoff_seconds(poll_seconds=5.0, idle_streak=streak, max_seconds=360.0)
        for streak in range(9)
    ]
    assert delays == [5.0, 10.0, 20.0, 40.0, 80.0, 160.0, 320.0, 360.0, 360.0]


def test_in_process_worker_runs_jobs_and_recovers_expired_lease() -> None:
    db_url = _db_url()
    github_id = 955_000_000 + (uuid4().int % 1_000_000)
    sha_stale = "1" * 40
    sha_api = "2" * 40
    slug_stale = f"stale-{uuid4().hex[:6]}"
    slug_api = f"inproc-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", slug_stale): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug_stale, "main", False, 10, sha_stale),
                files={
                    "README.md": b"# Stale Lease Repo\n",
                    "app.py": b"def hello():\n    return 'stale'\n",
                },
            ),
            ("pallets", slug_api): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug_api, "main", False, 10, sha_api),
                files={
                    "README.md": b"# In-Process Repo\n",
                    "service.py": b"def ping():\n    return 'pong'\n",
                },
            ),
        }
    )
    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient()
    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=github_id, username=f"inproc-{github_id}")
    )

    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": "test-ip-salt",
            "EMBEDDING_MODEL": "gemini-embedding-001",
            "EMBEDDING_DIM": "768",
            "LLM_MODEL": "fake-gemini-flash",
            "RUN_WORKER_IN_PROCESS": "true",
            "WORKER_POLL_SECONDS": "0.1",
            "JOB_LEASE_SECONDS": "60",
            "RATE_LIMIT_AUTH_PER_MIN": "100",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "100",
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    stale_job_id = None
    stale_repo_id = None

    try:
        # Seed a user + repo with a crashed running job whose lease already expired.
        with session_factory() as sess:
            user = User(github_id=github_id, username=f"inproc-{github_id}")
            sess.add(user)
            sess.flush()

            stale_repo = Repository(
                owner_user_id=user.id,
                github_owner="pallets",
                github_name=slug_stale,
                default_branch="main",
                status=RepoStatus.INDEXING.value,
            )
            sess.add(stale_repo)
            sess.flush()

            past = datetime.now(UTC) - timedelta(minutes=10)
            stale_job = Job(
                repo_id=stale_repo.id,
                type=JobType.INDEX_FULL.value,
                status=JobStatus.RUNNING.value,
                stage=JobStage.EMBED.value,
                target_sha=sha_stale,
                locked_by="dead-worker-1",
                started_at=past - timedelta(minutes=5),
                heartbeat_at=past - timedelta(minutes=5),
                lease_expires_at=past,
                attempt=1,
                max_attempts=3,
            )
            sess.add(stale_job)
            sess.commit()
            stale_job_id = stale_job.id
            stale_repo_id = stale_repo.id

        app = create_app(
            settings=settings,
            oauth_client=oauth,
            github_client=github,
            embedding_client=embedder,
            llm_client=llm,
        )

        with TestClient(app) as client:
            # 1. Expired lease is recovered and completed automatically by the in-process worker.
            def _stale_done() -> bool:
                with session_factory() as check_sess:
                    job_row = check_sess.get(Job, stale_job_id)
                    repo_row = check_sess.get(Repository, stale_repo_id)
                    return (
                        job_row is not None
                        and job_row.status == JobStatus.SUCCEEDED.value
                        and repo_row is not None
                        and repo_row.status == RepoStatus.READY.value
                    )

            _wait_until(_stale_done, timeout_seconds=10.0)

            # 2. Enqueue a new repo through the HTTP API and verify the worker processes it.
            login_resp = client.get("/api/v1/auth/github/login", follow_redirects=False)
            state = parse_qs(urlsplit(login_resp.headers["location"]).query)["state"][0]
            cb = client.get(
                f"/api/v1/auth/github/callback?code=c&state={state}",
                follow_redirects=False,
            )
            assert cb.status_code == 302

            created = client.post(
                "/api/v1/repos",
                json={"url": f"pallets/{slug_api}"},
                headers=_CSRF_HEADERS,
            )
            assert created.status_code == 202
            api_repo_id = created.json()["repo"]["id"]
            api_job_id = created.json()["job"]["id"]

            def _api_done() -> bool:
                r = client.get(f"/api/v1/jobs/{api_job_id}")
                return r.status_code == 200 and r.json()["job"]["status"] == "succeeded"

            _wait_until(_api_done, timeout_seconds=10.0)

            repo_detail = client.get(f"/api/v1/repos/{api_repo_id}")
            assert repo_detail.status_code == 200
            assert repo_detail.json()["status"] == "ready"
            assert repo_detail.json()["indexed_sha"] == sha_api

        assert app.state.in_process_worker is None
    finally:
        with session_factory() as cleanup:
            cleanup.execute(delete(User).where(User.github_id == github_id))
            cleanup.commit()
        engine.dispose()


def test_in_process_worker_parks_without_polling_db_until_woken(
    monkeypatch: object,
) -> None:
    db_url = _db_url()
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "RUN_WORKER_IN_PROCESS": "true",
            "WORKER_POLL_SECONDS": "0.02",
        }
    )

    calls = 0
    first_done = threading.Event()
    second_done = threading.Event()

    def _fake_cycle(*_args: object, **_kwargs: object) -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            first_done.set()
        elif calls >= 2:
            second_done.set()
        return False

    monkeypatch.setattr("app.worker.__main__.run_worker_cycle", _fake_cycle)  # type: ignore[attr-defined]
    monkeypatch.setattr("app.worker.__main__.has_pending_jobs", lambda _sess: False)  # type: ignore[attr-defined]

    worker = InProcessWorker(
        session_factory,
        settings=settings,
        github=FakeGitHubClient({}),
        embedder=FakeEmbeddingClient(),
        llm=FakeLLMClient(),
    )
    worker.start()
    try:
        assert first_done.wait(timeout=3.0)
        # Even across 10x the 20ms poll interval, an empty queue stays parked at 1 call.
        time.sleep(0.2)
        assert calls == 1

        worker.wake()
        assert second_done.wait(timeout=3.0)
        assert calls == 2
    finally:
        worker.stop()
        engine.dispose()
