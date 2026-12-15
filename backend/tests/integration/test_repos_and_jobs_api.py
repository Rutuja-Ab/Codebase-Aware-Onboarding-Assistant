"""Integration tests for /sample, /repos, /jobs, error matrix, cascades, and worker cancel."""

import os
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.chunk import Chunk
from app.models.enums import JobStatus, RepoStatus
from app.models.job import Job
from app.models.repository import Repository
from app.models.user import User
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.repositories.repositories import get_sample_repository
from app.services.ingestion.pipeline import process_next_queued_job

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


def _sign_in_client(
    *,
    db_url: str,
    github_id: int,
    github: FakeGitHubClient,
    max_repos_per_user: int = 2,
    max_source_mb: int = 50,
) -> TestClient:
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": "test-ip-salt",
            "MAX_REPOS_PER_USER": str(max_repos_per_user),
            "MAX_SOURCE_MB": str(max_source_mb),
            "RATE_LIMIT_AUTH_PER_MIN": "50",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "50",
            "RATE_LIMIT_GENERAL_PER_MIN": "200",
        }
    )
    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=github_id, username=f"owner-{github_id}")
    )
    client = TestClient(
        create_app(settings=settings, oauth_client=oauth, github_client=github),
        raise_server_exceptions=False,
    )
    login = client.get("/api/v1/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    client.get(f"/api/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)
    return client


def test_repos_and_jobs_lifecycle_error_matrix_and_auth_404() -> None:
    db_url = _db_url()
    sha = "a" * 40
    uid_a = 930_000_000 + (uuid4().int % 1_000_000)
    uid_b = 931_000_000 + (uuid4().int % 1_000_000)
    repo_slug_1 = f"demo-{uuid4().hex[:6]}"
    repo_slug_2 = f"demo2-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", repo_slug_1): FakeRepoFixture(
                metadata=RepoMetadata("pallets", repo_slug_1, "main", False, 128, sha),
                files={"src/app.py": b"def greet(name):\n    return f'hi {name}'\n"},
            ),
            ("pallets", repo_slug_2): FakeRepoFixture(
                metadata=RepoMetadata("pallets", repo_slug_2, "main", False, 64, sha),
                files={"README.md": b"# Demo\nHello\n"},
            ),
            ("pallets", "private-repo"): FakeRepoFixture(
                metadata=RepoMetadata("pallets", "private-repo", "main", True, 32, sha),
                files={},
            ),
            ("pallets", "huge-repo"): FakeRepoFixture(
                metadata=RepoMetadata("pallets", "huge-repo", "main", False, 100 * 1024, sha),
                files={},
            ),
        }
    )

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    client_a = _sign_in_client(db_url=db_url, github_id=uid_a, github=github, max_repos_per_user=1)
    client_b = _sign_in_client(db_url=db_url, github_id=uid_b, github=github, max_repos_per_user=2)
    anon_client = TestClient(
        create_app(
            settings=load_settings(
                env={
                    "APP_ENV": "test",
                    "APP_BASE_URL": "http://localhost:8000",
                    "DATABASE_URL": db_url,
                }
            ),
            github_client=github,
        )
    )

    try:
        # 1. Anonymous caller cannot create or list repos -> 401 unauthenticated.
        assert (
            anon_client.post(
                "/api/v1/repos",
                json={"url": f"https://github.com/pallets/{repo_slug_1}"},
                headers=_CSRF_HEADERS,
            ).status_code
            == 401
        )
        assert anon_client.get("/api/v1/repos").status_code == 401

        # 2. Error matrix on POST /repos.
        bad_url = client_a.post(
            "/api/v1/repos",
            json={"url": "http://169.254.169.254/latest"},
            headers=_CSRF_HEADERS,
        )
        assert bad_url.status_code == 422
        assert bad_url.json()["error"]["code"] == "repo_url_invalid"

        missing = client_a.post(
            "/api/v1/repos",
            json={"url": "https://github.com/pallets/does-not-exist"},
            headers=_CSRF_HEADERS,
        )
        assert missing.status_code == 422
        assert missing.json()["error"]["code"] == "repo_not_found_on_github"

        private = client_a.post(
            "/api/v1/repos",
            json={"url": "https://github.com/pallets/private-repo"},
            headers=_CSRF_HEADERS,
        )
        assert private.status_code == 422
        assert private.json()["error"]["code"] == "repo_not_public"

        huge = client_a.post(
            "/api/v1/repos",
            json={"url": "pallets/huge-repo"},
            headers=_CSRF_HEADERS,
        )
        assert huge.status_code == 422
        assert huge.json()["error"]["code"] == "repo_too_large"
        assert huge.json()["error"]["details"]["limit_mb"] == 50

        # 3. Create repo via shorthand owner/repo -> 202 + Location.
        created = client_a.post(
            "/api/v1/repos",
            json={"url": f"pallets/{repo_slug_1}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        body = created.json()
        repo_id = body["repo"]["id"]
        job_id = body["job"]["id"]
        assert created.headers["Location"] == f"/api/v1/jobs/{job_id}"
        assert body["repo"]["status"] == "queued"
        assert body["job"]["status"] == "queued"

        # 4. Repo limit reached -> 409 repo_limit_reached.
        over_limit = client_a.post(
            "/api/v1/repos",
            json={"url": f"https://github.com/pallets/{repo_slug_2}"},
            headers=_CSRF_HEADERS,
        )
        assert over_limit.status_code == 409
        assert over_limit.json()["error"]["code"] == "repo_limit_reached"

        # 5. Non-owner B gets 404 on every repo/job route.
        assert client_b.get(f"/api/v1/repos/{repo_id}").status_code == 404
        assert client_b.delete(f"/api/v1/repos/{repo_id}", headers=_CSRF_HEADERS).status_code == 404
        assert client_b.get(f"/api/v1/jobs/{job_id}").status_code == 404
        assert (
            client_b.post(f"/api/v1/jobs/{job_id}/retry", headers=_CSRF_HEADERS).status_code == 404
        )

        # 6. Retrying a non-failed job returns 409 job_not_retryable.
        not_retryable = client_a.post(f"/api/v1/jobs/{job_id}/retry", headers=_CSRF_HEADERS)
        assert not_retryable.status_code == 409
        assert not_retryable.json()["error"]["code"] == "job_not_retryable"

        # 7. Worker claims and finishes the queued job; duplicate repo check returns 409.
        run_res = process_next_queued_job(
            session_factory,
            worker_id="test-worker-1",
            github=github,
            embedder=FakeEmbeddingClient(),
            embedding_model="gemini-embedding-001",
        )
        assert run_res is not None
        assert run_res.status == JobStatus.SUCCEEDED.value

        detail = client_a.get(f"/api/v1/repos/{repo_id}").json()
        assert detail["status"] == RepoStatus.READY.value
        assert detail["counts"]["chunks"] >= 1
        assert detail["capabilities"]["can_ask"] is True
        assert detail["capabilities"]["can_delete"] is True

        # 8. Simulate a failed job and verify retry spawns a new job (202).
        with session_factory() as sess:
            failed_job = Job(
                repo_id=UUID(repo_id),
                type="index_full",
                status=JobStatus.FAILED.value,
                max_attempts=3,
                error_code="github_unavailable",
                error_detail="Transient test failure.",
            )
            sess.add(failed_job)
            sess.commit()
            failed_job_id = str(failed_job.id)

        retried = client_a.post(f"/api/v1/jobs/{failed_job_id}/retry", headers=_CSRF_HEADERS)
        assert retried.status_code == 202
        retried_id = retried.json()["job"]["id"]
        assert retried_id != failed_job_id
        assert retried.headers["Location"] == f"/api/v1/jobs/{retried_id}"

        # 9. Delete cascade leaves zero rows in repositories, jobs, and chunks.
        deleted = client_a.delete(f"/api/v1/repos/{repo_id}", headers=_CSRF_HEADERS)
        assert deleted.status_code == 204
        with session_factory() as sess:
            assert sess.scalar(select(Repository).where(Repository.id == UUID(repo_id))) is None
            assert sess.scalar(select(Job).where(Job.repo_id == UUID(repo_id))) is None
            assert sess.scalar(select(Chunk).where(Chunk.repo_id == UUID(repo_id))) is None

        # 10. Sample repo: readable via GET /sample, write DELETE returns 404 to everyone.
        with session_factory() as sess:
            sample = get_sample_repository(sess)
            created_sample = False
            if sample is None:
                sample = Repository(
                    owner_user_id=None,
                    is_sample=True,
                    github_owner="pallets",
                    github_name=f"sample-{uuid4().hex[:6]}",
                    default_branch="main",
                    status=RepoStatus.READY.value,
                    indexed_sha=sha,
                    embedding_model="gemini-embedding-001",
                    embedding_dim=768,
                )
                sess.add(sample)
                sess.commit()
                created_sample = True
            sample_id = str(sample.id)

        try:
            sample_resp = anon_client.get("/api/v1/sample")
            assert sample_resp.status_code == 200
            assert sample_resp.json()["id"] == sample_id
            assert (
                client_a.delete(f"/api/v1/repos/{sample_id}", headers=_CSRF_HEADERS).status_code
                == 404
            )
        finally:
            if created_sample:
                with session_factory() as sess:
                    sess.execute(delete(Repository).where(Repository.id == UUID(sample_id)))
                    sess.commit()
    finally:
        with session_factory() as cleanup:
            cleanup.execute(delete(User).where(User.github_id.in_([uid_a, uid_b])))
            cleanup.commit()
        engine.dispose()


def test_worker_cancellation_when_repo_deleted_mid_run_never_publishes() -> None:
    db_url = _db_url()
    sha = "b" * 40
    uid = 932_000_000 + (uuid4().int % 1_000_000)
    slug = f"cancel-{uuid4().hex[:6]}"
    github = FakeGitHubClient(
        {
            ("pallets", slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug, "main", False, 32, sha),
                files={"app.py": b"def run():\n    return 42\n"},
            )
        }
    )

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    client = _sign_in_client(db_url=db_url, github_id=uid, github=github)
    try:
        created = client.post(
            "/api/v1/repos",
            json={"url": f"https://github.com/pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        repo_id = UUID(created.json()["repo"]["id"])

        deleted_once = {"done": False}

        class _CancelingEmbedder(FakeEmbeddingClient):
            def embed_texts(self, texts):  # type: ignore[override]
                if not deleted_once["done"]:
                    deleted_once["done"] = True
                    assert client.delete(
                        f"/api/v1/repos/{repo_id}",
                        headers=_CSRF_HEADERS,
                    ).status_code == 204
                return super().embed_texts(texts)

        res = process_next_queued_job(
            session_factory,
            worker_id="cancel-worker",
            github=github,
            embedder=_CancelingEmbedder(),
            embedding_model="gemini-embedding-001",
        )
        assert res is not None
        assert res.status == "canceled"

        with session_factory() as check_sess:
            assert check_sess.scalar(select(Repository).where(Repository.id == repo_id)) is None
            assert check_sess.scalar(select(Chunk).where(Chunk.repo_id == repo_id)) is None
    finally:
        with session_factory() as cleanup:
            cleanup.execute(delete(User).where(User.github_id == uid))
            cleanup.commit()
        engine.dispose()


def test_job_cancel_stops_active_job_and_cleans_staged_chunks() -> None:
    db_url = _db_url()
    sha = "c" * 40
    uid_owner = 933_000_000 + (uuid4().int % 1_000_000)
    uid_other = uid_owner + 1
    slug = f"stop-{uuid4().hex[:6]}"
    github = FakeGitHubClient(
        {
            ("pallets", slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug, "main", False, 32, sha),
                files={"app.py": b"def run():\n    return 42\n"},
            )
        }
    )

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    owner_client = _sign_in_client(db_url=db_url, github_id=uid_owner, github=github)
    other_client = _sign_in_client(db_url=db_url, github_id=uid_other, github=github)
    try:
        created = owner_client.post(
            "/api/v1/repos",
            json={"url": f"https://github.com/pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        repo_id = UUID(created.json()["repo"]["id"])
        job_id = created.json()["job"]["id"]

        # Non-owner receives 404 when attempting to cancel.
        assert (
            other_client.post(f"/api/v1/jobs/{job_id}/cancel", headers=_CSRF_HEADERS).status_code
            == 404
        )

        # Simulate cancel arriving mid-embedding while worker is running.
        canceled_once = {"done": False}

        class _StoppingEmbedder(FakeEmbeddingClient):
            def embed_texts(self, texts):  # type: ignore[override]
                if not canceled_once["done"]:
                    canceled_once["done"] = True
                    resp = owner_client.post(
                        f"/api/v1/jobs/{job_id}/cancel",
                        headers=_CSRF_HEADERS,
                    )
                    assert resp.status_code == 200
                    job_payload = resp.json()["job"]
                    assert job_payload["status"] == JobStatus.FAILED.value
                    assert job_payload["error"]["code"] == "job_canceled"
                    assert job_payload["can_retry"] is True
                return super().embed_texts(texts)

        res = process_next_queued_job(
            session_factory,
            worker_id="stop-worker",
            github=github,
            embedder=_StoppingEmbedder(),
            embedding_model="gemini-embedding-001",
        )
        assert res is not None
        assert res.status == "canceled"

        # Canceling an already-finished job returns 409 job_not_cancelable.
        second_cancel = owner_client.post(
            f"/api/v1/jobs/{job_id}/cancel",
            headers=_CSRF_HEADERS,
        )
        assert second_cancel.status_code == 409
        assert second_cancel.json()["error"]["code"] == "job_not_cancelable"

        # Repo stays unindexed/failed cleanly and has zero staged or published chunks.
        detail = owner_client.get(f"/api/v1/repos/{repo_id}").json()
        assert detail["status"] == RepoStatus.FAILED.value
        assert detail["counts"]["chunks"] == 0
        with session_factory() as check_sess:
            assert check_sess.scalar(select(Chunk).where(Chunk.repo_id == repo_id)) is None
    finally:
        with session_factory() as cleanup:
            cleanup.execute(delete(User).where(User.github_id.in_([uid_owner, uid_other])))
            cleanup.commit()
        engine.dispose()
