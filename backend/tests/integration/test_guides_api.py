"""Integration tests for onboarding guide generation, resume, pruning, quota refund, and download."""

import os
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.errors import ErrorCode
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.citation import Citation
from app.models.enums import JobStatus, RepoStatus
from app.models.onboarding_guide import OnboardingGuide
from app.models.repository import Repository
from app.models.user import User
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import PermanentProviderError, TransientProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.providers.llm.base import LLMResponse
from app.providers.llm.fake import FakeLLMClient
from app.services.guides.sections import GUIDE_SECTIONS
from app.services.guides.service import process_next_guide_job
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
    max_guides_per_day: int = 5,
) -> TestClient:
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": "test-ip-salt",
            "MAX_GUIDES_PER_DAY": str(max_guides_per_day),
            "RATE_LIMIT_AUTH_PER_MIN": "100",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "100",
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )
    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=github_id, username=f"guide-user-{github_id}")
    )
    client = TestClient(
        create_app(settings=settings, oauth_client=oauth, github_client=github),
        raise_server_exceptions=False,
    )
    login = client.get("/api/v1/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    client.get(f"/api/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)
    return client


def test_guides_lifecycle_resume_pruning_download_and_auth() -> None:
    db_url = _db_url()
    sha = "f" * 40
    uid_a = 950_000_000 + (uuid4().int % 1_000_000)
    uid_b = 951_000_000 + (uuid4().int % 1_000_000)
    slug = f"guide-repo-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug, "main", False, 128, sha),
                files={
                    "README.md": (
                        f"# {slug}\n\n"
                        "Install dependencies with `pip install -e .` and run `pytest`.\n"
                    ).encode("utf-8"),
                    "src/app.py": (
                        b"class Engine:\n"
                        b'    """Core orchestration class."""\n'
                        b"    def run(self) -> str:\n"
                        b'        return "ok"\n'
                    ),
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()
    client_a = _sign_in_client(db_url=db_url, github_id=uid_a, github=github, max_guides_per_day=5)
    client_b = _sign_in_client(db_url=db_url, github_id=uid_b, github=github, max_guides_per_day=5)

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    repo_id: UUID | None = None

    try:
        created_repo = client_a.post(
            "/api/v1/repos",
            json={"url": f"pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created_repo.status_code == 202
        repo_id = UUID(created_repo.json()["repo"]["id"])

        # Precondition: repo not ready -> 409 repo_not_ready; active job -> 409 when ready.
        assert (
            client_a.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS).status_code
            == 409
        )

        idx_res = process_next_queued_job(
            session_factory,
            worker_id="guide-test-worker",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
        )
        assert idx_res is not None and idx_res.status == "succeeded"

        # Enqueue v1 guide -> returns 202 with Location; unreadable while still generating.
        g1_resp = client_a.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS)
        assert g1_resp.status_code == 202
        assert g1_resp.headers["Location"].startswith("/api/v1/jobs/")
        g1_id = UUID(g1_resp.json()["guide"]["id"])
        g1_job_id = g1_resp.json()["job"]["id"]
        assert g1_resp.json()["guide"]["status"] == "generating"

        # Only one active job allowed per repo -> 409 job_in_progress.
        dup_resp = client_a.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS)
        assert dup_resp.status_code == 409
        assert dup_resp.json()["error"]["code"] == "job_in_progress"

        # Generating guide is hidden from GET /guides/{id}, /download, and GET /repos/{id}/guides.
        assert client_a.get(f"/api/v1/guides/{g1_id}").status_code == 404
        assert client_a.get(f"/api/v1/guides/{g1_id}/download").status_code == 404
        assert client_a.get(f"/api/v1/repos/{repo_id}/guides").json()["items"] == []

        # Simulate mid-run failure on call #3 (after 2 sections checkpointed) -> verify resume!
        class FailOnThirdCallLLM:
            def __init__(self) -> None:
                self.calls = 0

            def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
                self.calls += 1
                if self.calls == 3:
                    raise TransientProviderError(
                        code=ErrorCode.LLM_UNAVAILABLE,
                        message="Simulated section 3 failure.",
                    )
                return LLMResponse(
                    text="Section fact supported by repository context [1].",
                    model="fake-guide-llm",
                    input_tokens=10,
                    output_tokens=10,
                )

            def stream(self, *, system_prompt: str, user_prompt: str):
                yield "unused"

        fail_mid_llm = FailOnThirdCallLLM()
        res1 = process_next_guide_job(
            session_factory,
            worker_id="guide-worker",
            embedder=embedder,
            llm=fail_mid_llm,
        )
        assert res1 is not None
        assert res1.status == JobStatus.FAILED.value
        assert res1.sections_completed == 2
        assert res1.refunded_quota is False

        # Retrying the failed guide job resumes from section 3 and completes all 6 sections!
        retry_resp = client_a.post(f"/api/v1/jobs/{g1_job_id}/retry", headers=_CSRF_HEADERS)
        assert retry_resp.status_code == 202
        ok_llm = FakeLLMClient(scripted_reply="Grounded guide details [1].")
        res2 = process_next_guide_job(
            session_factory,
            worker_id="guide-worker",
            embedder=embedder,
            llm=ok_llm,
        )
        assert res2 is not None
        assert res2.status == JobStatus.SUCCEEDED.value
        assert res2.sections_completed == len(GUIDE_SECTIONS)

        # Detail & download work for owner; non-owner gets 404 everywhere.
        detail = client_a.get(f"/api/v1/guides/{g1_id}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["status"] == "complete"
        for spec in GUIDE_SECTIONS:
            assert f"## {spec.title}" in body["content_md"]
        assert "[1]" in body["content_md"]
        assert "[2]" in body["content_md"]
        assert "[3]" in body["content_md"]
        assert "[6]" in body["content_md"]
        assert len(body["citations"]) == 6
        guide_cit_id = body["citations"][0]["id"]

        # Guide citations accessible via /api/v1/citations/{id} for owner only.
        assert client_a.get(f"/api/v1/citations/{guide_cit_id}").status_code == 200
        assert client_b.get(f"/api/v1/citations/{guide_cit_id}").status_code == 404

        dl = client_a.get(f"/api/v1/guides/{g1_id}/download")
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith("text/markdown")
        assert "attachment; filename=" in dl.headers["content-disposition"]
        assert "## Sources" in dl.text
        assert f"https://github.com/pallets/{slug}/blob/{sha}/" in dl.text

        assert client_b.get(f"/api/v1/repos/{repo_id}/guides").status_code == 404
        assert client_b.get(f"/api/v1/guides/{g1_id}").status_code == 404
        assert client_b.get(f"/api/v1/guides/{g1_id}/download").status_code == 404

        # Latest-3 pruning: create v2, v3, v4 -> v1 is pruned cleanly from DB.
        for _ in range(3):
            enq = client_a.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS)
            assert enq.status_code == 202
            done = process_next_guide_job(
                session_factory,
                worker_id="guide-worker",
                embedder=embedder,
                llm=ok_llm,
            )
            assert done is not None and done.status == JobStatus.SUCCEEDED.value

        listed = client_a.get(f"/api/v1/repos/{repo_id}/guides")
        assert listed.status_code == 200
        versions = [item["version"] for item in listed.json()["items"]]
        assert versions == [4, 3, 2]
        assert "content_md" not in listed.json()["items"][0]

        with session_factory() as sess:
            v1_row = sess.scalar(select(OnboardingGuide).where(OnboardingGuide.id == g1_id))
            assert v1_row is None
            assert (
                sess.scalar(select(Citation).where(Citation.guide_id == g1_id)) is None
            )
    finally:
        with session_factory() as sess:
            if repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == repo_id))
            sess.execute(delete(User).where(User.github_id.in_([uid_a, uid_b])))
            sess.commit()
        engine.dispose()


def test_guide_quota_enforcement_and_refund_on_zero_section_failure() -> None:
    db_url = _db_url()
    sha = "1" * 40
    uid = 952_000_000 + (uuid4().int % 1_000_000)
    slug = f"guide-quota-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug, "main", False, 64, sha),
                files={
                    "README.md": b"# Quota Test\n\nSimple docs without code chunks.\n",
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()
    client = _sign_in_client(db_url=db_url, github_id=uid, github=github, max_guides_per_day=1)

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    repo_id: UUID | None = None

    try:
        created = client.post("/api/v1/repos", json={"url": f"pallets/{slug}"}, headers=_CSRF_HEADERS)
        repo_id = UUID(created.json()["repo"]["id"])
        idx = process_next_queued_job(
            session_factory,
            worker_id="quota-worker",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
        )
        assert idx is not None and idx.status == "succeeded"

        # Request guide -> reserves daily guide quota (used=1, remaining=0).
        enq1 = client.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS)
        assert enq1.status_code == 202
        assert client.get("/api/v1/usage").json()["limits"]["guide"]["used"] == 1

        # Fail permanently before ANY section completes -> refunds guide quota (used=0).
        perm_fail_llm = FakeLLMClient(
            fail_with=PermanentProviderError(
                code=ErrorCode.LLM_UNAVAILABLE,
                message="Invalid LLM configuration.",
            )
        )
        run1 = process_next_guide_job(
            session_factory,
            worker_id="quota-worker",
            embedder=embedder,
            llm=perm_fail_llm,
        )
        assert run1 is not None
        assert run1.status == JobStatus.FAILED.value
        assert run1.sections_completed == 0
        assert run1.refunded_quota is True
        assert client.get("/api/v1/usage").json()["limits"]["guide"]["used"] == 0

        # Succeed on second attempt -> consumes quota (used=1); next guide hits 429 quota_exceeded.
        enq2 = client.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS)
        assert enq2.status_code == 202
        run2 = process_next_guide_job(
            session_factory,
            worker_id="quota-worker",
            embedder=embedder,
            llm=FakeLLMClient(scripted_reply="Complete guide [1]."),
        )
        assert run2 is not None and run2.status == JobStatus.SUCCEEDED.value
        completed_guide = client.get(f"/api/v1/guides/{enq2.json()['guide']['id']}").json()
        assert "Insufficient evidence" in completed_guide["content_md"]

        over_limit = client.post(f"/api/v1/repos/{repo_id}/guides", headers=_CSRF_HEADERS)
        assert over_limit.status_code == 429
        assert over_limit.json()["error"]["code"] == "quota_exceeded"
        assert over_limit.json()["error"]["details"]["limit"] == "guide"
        assert "Retry-After" in over_limit.headers
    finally:
        with session_factory() as sess:
            if repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == repo_id))
            sess.execute(delete(User).where(User.github_id == uid))
            sess.commit()
        engine.dispose()
