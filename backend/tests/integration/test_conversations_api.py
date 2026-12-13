"""Integration tests for conversations, SSE streaming Q&A, citations, feedback, and starter questions."""

import json
import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.errors import ErrorCode
from app.core.security import hash_client_ip
from app.db.session import create_db_engine, create_session_factory
from app.models.enums import RepoStatus
from app.models.repository import Repository
from app.models.usage_counter import UsageCounter
from app.models.user import User
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import TransientProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.providers.llm.fake import FakeLLMClient
from app.services.ingestion.pipeline import index_repository, process_next_queued_job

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


def _parse_sse(raw_text: str) -> list[tuple[str, dict[str, object]]]:
    """Parse SSE text/event-stream frames into (event_name, json_payload) pairs."""
    events: list[tuple[str, dict[str, object]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = [line for line in block.splitlines() if not line.startswith(":")]
        if not lines:
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in lines:
            if line.startswith("event: "):
                event_name = line[len("event: ") :].strip()
            elif line.startswith("data: "):
                data_lines.append(line[len("data: ") :])
        if event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def _make_settings(
    db_url: str,
    *,
    max_questions: int = 50,
    max_anon_questions: int = 10,
    ip_hash_salt: str = "test-ip-salt",
):
    return load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": ip_hash_salt,
            "EMBEDDING_MODEL": "gemini-embedding-001",
            "EMBEDDING_DIM": "768",
            "LLM_MODEL": "fake-gemini-flash",
            "MAX_QUESTIONS_PER_DAY": str(max_questions),
            "MAX_ANON_QUESTIONS_PER_IP_PER_DAY": str(max_anon_questions),
            "RATE_LIMIT_AUTH_PER_MIN": "100",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "100",
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )


def _sign_in_client(
    *,
    settings,
    github_id: int,
    github: FakeGitHubClient,
    embedder: FakeEmbeddingClient,
    llm,
) -> TestClient:
    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=github_id, username=f"conv-user-{github_id}")
    )
    app = _create_test_app(
        settings=settings,
        oauth=oauth,
        github=github,
        embedder=embedder,
        llm=llm,
    )
    client = TestClient(app, raise_server_exceptions=False)
    login = client.get("/api/v1/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    client.get(f"/api/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)
    return client


def _create_test_app(*, settings, oauth, github, embedder, llm):
    from app.main import create_app

    return create_app(
        settings=settings,
        oauth_client=oauth,
        github_client=github,
        embedding_client=embedder,
        llm_client=llm,
    )


def _fixture_repo(owner: str, name: str, sha: str) -> FakeRepoFixture:
    return FakeRepoFixture(
        metadata=RepoMetadata(owner, name, "main", False, 128, sha),
        files={
            "README.md": (
                f"# {name}\n\nAuthentication and token helpers live in src/auth.py.\n"
            ).encode("utf-8"),
            "src/auth.py": (
                b"def verify_token(token: str) -> bool:\n"
                b'    """Check whether token starts with valid prefix."""\n'
                b"    return token.startswith('tok_')\n"
            ),
        },
    )


def test_conversations_sse_citations_feedback_starter_and_isolation() -> None:
    db_url = _db_url()
    sha = "b" * 40
    uid_a = 940_000_000 + (uuid4().int % 1_000_000)
    uid_b = 941_000_000 + (uuid4().int % 1_000_000)
    slug = f"conv-repo-{uuid4().hex[:6]}"

    github = FakeGitHubClient({("pallets", slug): _fixture_repo("pallets", slug, sha)})
    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient(
        scripted_reply="Token validation runs in verify_token [1] and nowhere else [99].",
        chunk_size=12,
    )
    settings = _make_settings(db_url)
    client_a = _sign_in_client(
        settings=settings, github_id=uid_a, github=github, embedder=embedder, llm=llm
    )
    client_b = _sign_in_client(
        settings=settings, github_id=uid_b, github=github, embedder=embedder, llm=llm
    )

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    repo_id: UUID | None = None

    try:
        # 1. Create and index User A's repo.
        created = client_a.post(
            "/api/v1/repos",
            json={"url": f"pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        repo_id = UUID(created.json()["repo"]["id"])

        # Precondition: starter questions work once ready; posting before ready returns 409 repo_not_ready.
        pre_conv = client_a.post(
            f"/api/v1/repos/{repo_id}/conversations",
            headers=_CSRF_HEADERS,
        )
        assert pre_conv.status_code == 201
        pre_conv_id = pre_conv.json()["id"]
        not_ready = client_a.post(
            f"/api/v1/conversations/{pre_conv_id}/messages",
            json={"content": "How does verify_token work?"},
            headers=_CSRF_HEADERS,
        )
        assert not_ready.status_code == 409
        assert not_ready.json()["error"]["code"] == "repo_not_ready"

        indexed = process_next_queued_job(
            session_factory,
            worker_id="test-worker-1",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
        )
        assert indexed is not None
        assert indexed.status == "succeeded"

        # 2. Starter questions: deterministic, 3-5 items, no LLM call.
        llm.recorded_calls.clear()
        starter = client_a.get(f"/api/v1/repos/{repo_id}/starter-questions")
        assert starter.status_code == 200
        starter_items = starter.json()["items"]
        assert 3 <= len(starter_items) <= 5
        assert any("README.md" in q or "src/" in q or "src/auth.py" in q for q in starter_items)
        assert llm.recorded_calls == []

        # Cross-user cannot read starter questions or conversations -> 404.
        assert client_b.get(f"/api/v1/repos/{repo_id}/starter-questions").status_code == 404

        # 3. Turn 1 SSE stream: check event sequence and citation validation ([99] dropped).
        conv_resp = client_a.post(
            f"/api/v1/repos/{repo_id}/conversations",
            headers=_CSRF_HEADERS,
        )
        assert conv_resp.status_code == 201
        conv_id = conv_resp.json()["id"]

        stream_resp = client_a.post(
            f"/api/v1/conversations/{conv_id}/messages",
            json={"content": "How does verify_token validate tokens?", "filters": {"source_types": ["code", "doc"]}},
            headers=_CSRF_HEADERS,
        )
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith("text/event-stream")
        events = _parse_sse(stream_resp.text)
        names = [name for name, _ in events]
        assert names[0] == "start"
        assert names[1] == "status" and events[1][1]["phase"] == "retrieving"
        assert names[2] == "sources" and len(events[2][1]["items"]) >= 1
        assert names[3] == "status" and events[3][1]["phase"] == "generating"
        assert "token" in names
        assert names[-1] == "done"

        done_payload = events[-1][1]
        assert "[1]" in done_payload["content"]
        assert "[99]" not in done_payload["content"]
        assert done_payload["partially_unsupported"] is True
        assert done_payload["status"] == "complete"
        assert len(done_payload["citations"]) == 1
        assert done_payload["usage"]["limits"]["question"]["used"] == 1
        citation_id = done_payload["citations"][0]["id"]
        assistant_msg_id = done_payload["message_id"]
        user_msg_id = events[0][1]["user_message_id"]

        # Turn 1 skipped rewrite -> only 1 LLM call recorded (answer stream).
        assert len(llm.recorded_calls) == 1

        # 4. Turn 2 triggers follow-up rewrite (llm.generate) + answer stream (llm.stream).
        llm.recorded_calls.clear()
        turn2 = client_a.post(
            f"/api/v1/conversations/{conv_id}/messages",
            json={"content": "What prefix does it check?"},
            headers=_CSRF_HEADERS,
        )
        assert turn2.status_code == 200
        assert len(llm.recorded_calls) == 2

        # 5. List conversations, inspect thread, inspect citation, upsert feedback.
        listed = client_a.get(f"/api/v1/repos/{repo_id}/conversations")
        assert listed.status_code == 200
        convs = {item["id"]: item for item in listed.json()["items"]}
        assert conv_id in convs
        assert convs[conv_id]["preview"] == "How does verify_token validate tokens?"

        detail = client_a.get(f"/api/v1/conversations/{conv_id}")
        assert detail.status_code == 200
        msgs = detail.json()["messages"]
        assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
        assert msgs[1]["citations"][0]["id"] == citation_id
        assert msgs[1]["citations"][0]["github_url"].startswith(f"https://github.com/pallets/{slug}/blob/{sha}/")

        cit_detail = client_a.get(f"/api/v1/citations/{citation_id}")
        assert cit_detail.status_code == 200
        assert "verify_token" in cit_detail.json()["snippet"]

        # Feedback on user message -> 422 validation_error; upsert on assistant message -> 200 idempotent.
        bad_fb = client_a.put(
            f"/api/v1/messages/{user_msg_id}/feedback",
            json={"rating": "helpful"},
            headers=_CSRF_HEADERS,
        )
        assert bad_fb.status_code == 422
        assert bad_fb.json()["error"]["code"] == "validation_error"

        fb1 = client_a.put(
            f"/api/v1/messages/{assistant_msg_id}/feedback",
            json={"rating": "helpful", "comment": "Clear explanation"},
            headers=_CSRF_HEADERS,
        )
        assert fb1.status_code == 200
        assert fb1.json()["rating"] == "helpful"

        fb2 = client_a.put(
            f"/api/v1/messages/{assistant_msg_id}/feedback",
            json={"rating": "not_helpful", "comment": "Updated"},
            headers=_CSRF_HEADERS,
        )
        assert fb2.status_code == 200
        assert fb2.json()["rating"] == "not_helpful"

        detail_after_fb = client_a.get(f"/api/v1/conversations/{conv_id}")
        assert detail_after_fb.json()["messages"][1]["my_feedback"] == "not_helpful"

        # 6. Cross-user isolation -> 404 everywhere.
        assert client_b.get(f"/api/v1/repos/{repo_id}/conversations").status_code == 404
        assert client_b.get(f"/api/v1/conversations/{conv_id}").status_code == 404
        assert (
            client_b.post(
                f"/api/v1/conversations/{conv_id}/messages",
                json={"content": "Sneaky ask"},
                headers=_CSRF_HEADERS,
            ).status_code
            == 404
        )
        assert client_b.get(f"/api/v1/citations/{citation_id}").status_code == 404
        assert (
            client_b.put(
                f"/api/v1/messages/{assistant_msg_id}/feedback",
                json={"rating": "helpful"},
                headers=_CSRF_HEADERS,
            ).status_code
            == 404
        )

        # 7. Embedding model mismatch precondition -> 409 repo_reindex_required.
        with session_factory() as sess:
            repo_row = sess.scalar(select(Repository).where(Repository.id == repo_id))
            assert repo_row is not None
            repo_row.embedding_model = "old-embedding-model"
            sess.commit()

        mismatch = client_a.post(
            f"/api/v1/conversations/{conv_id}/messages",
            json={"content": "Should reject before streaming"},
            headers=_CSRF_HEADERS,
        )
        assert mismatch.status_code == 409
        assert mismatch.json()["error"]["code"] == "repo_reindex_required"
    finally:
        with session_factory() as sess:
            if repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == repo_id))
            sess.execute(delete(User).where(User.github_id.in_([uid_a, uid_b])))
            sess.commit()
        engine.dispose()


def test_quota_refund_midstream_partial_and_conversation_busy() -> None:
    db_url = _db_url()
    sha = "c" * 40
    uid = 942_000_000 + (uuid4().int % 1_000_000)
    slug = f"busy-repo-{uuid4().hex[:6]}"
    github = FakeGitHubClient({("pallets", slug): _fixture_repo("pallets", slug, sha)})
    embedder = FakeEmbeddingClient()
    settings = _make_settings(db_url, max_questions=3)

    entered_stream = threading.Event()
    release_stream = threading.Event()

    class BlockingThenNormalLLM:
        model = "blocking-fake"

        def __init__(self) -> None:
            self.block_next = True

        def generate(self, *, system_prompt: str, user_prompt: str):
            raise AssertionError("not expected on single-turn thread")

        def stream(self, *, system_prompt: str, user_prompt: str) -> Iterator[str]:
            if self.block_next:
                self.block_next = False
                entered_stream.set()
                release_stream.wait(timeout=5.0)
            yield "Blocking answer [1]."

    blocking_llm = BlockingThenNormalLLM()
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    repo_id: UUID | None = None

    try:
        client = _sign_in_client(
            settings=settings, github_id=uid, github=github, embedder=embedder, llm=blocking_llm
        )
        created = client.post(
            "/api/v1/repos",
            json={"url": f"pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        repo_id = UUID(created.json()["repo"]["id"])

        indexed = process_next_queued_job(
            session_factory,
            worker_id="test-worker-2",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
        )
        assert indexed is not None
        assert indexed.status == "succeeded"

        conv1 = client.post(
            f"/api/v1/repos/{repo_id}/conversations", headers=_CSRF_HEADERS
        ).json()["id"]

        # A. Concurrent turn on same conversation returns 409 conversation_busy.
        def _send_turn1():
            return client.post(
                f"/api/v1/conversations/{conv1}/messages",
                json={"content": "First concurrent turn"},
                headers=_CSRF_HEADERS,
            )

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_send_turn1)
            assert entered_stream.wait(timeout=5.0)
            busy = client.post(
                f"/api/v1/conversations/{conv1}/messages",
                json={"content": "Concurrent overlapping turn"},
                headers=_CSRF_HEADERS,
            )
            assert busy.status_code == 409
            assert busy.json()["error"]["code"] == "conversation_busy"
            release_stream.set()
            turn1_resp = future.result(timeout=5.0)
            assert turn1_resp.status_code == 200

        assert client.get("/api/v1/usage").json()["limits"]["question"]["used"] == 1

        # B. Pre-output provider failure refunds quota (fresh thread -> no output produced -> used stays 1).
        conv2 = client.post(
            f"/api/v1/repos/{repo_id}/conversations", headers=_CSRF_HEADERS
        ).json()["id"]
        pre_fail_llm = FakeLLMClient(
            fail_with=TransientProviderError(
                code=ErrorCode.LLM_UNAVAILABLE,
                message="LLM down before token 1.",
            )
        )
        client.app.state.llm_client = pre_fail_llm
        pre_fail_resp = client.post(
            f"/api/v1/conversations/{conv2}/messages",
            json={"content": "How does auth work?"},
            headers=_CSRF_HEADERS,
        )
        assert pre_fail_resp.status_code == 200
        pre_events = _parse_sse(pre_fail_resp.text)
        assert pre_events[-1][0] == "error"
        assert pre_events[-1][1]["partial"] is False
        assert pre_events[-1][1]["retryable"] is True
        assert client.get("/api/v1/usage").json()["limits"]["question"]["used"] == 1

        # C. Mid-stream provider failure saves partial answer as incomplete & does NOT refund quota.
        conv3 = client.post(
            f"/api/v1/repos/{repo_id}/conversations", headers=_CSRF_HEADERS
        ).json()["id"]
        mid_fail_llm = FakeLLMClient(
            scripted_reply="Partial reply [1] before drop",
            chunk_size=8,
            fail_after_chunks=2,
            fail_with=TransientProviderError(
                code=ErrorCode.LLM_UNAVAILABLE,
                message="Stream interrupted.",
            ),
        )
        client.app.state.llm_client = mid_fail_llm
        mid_fail_resp = client.post(
            f"/api/v1/conversations/{conv3}/messages",
            json={"content": "Explain verify_token"},
            headers=_CSRF_HEADERS,
        )
        assert mid_fail_resp.status_code == 200
        mid_events = _parse_sse(mid_fail_resp.text)
        assert any(name == "token" for name, _ in mid_events)
        assert mid_events[-1][0] == "error"
        assert mid_events[-1][1]["partial"] is True

        conv3_detail = client.get(f"/api/v1/conversations/{conv3}").json()
        assert len(conv3_detail["messages"]) == 2
        assert conv3_detail["messages"][1]["status"] == "incomplete"
        assert "Partial reply" in conv3_detail["messages"][1]["content"]
        assert client.get("/api/v1/usage").json()["limits"]["question"]["used"] == 2
    finally:
        with session_factory() as sess:
            if repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == repo_id))
            sess.execute(delete(User).where(User.github_id == uid))
            sess.commit()
        engine.dispose()


def test_anonymous_visitor_sample_repo_only_and_ip_quota() -> None:
    db_url = _db_url()
    sha = "d" * 40
    uid_owner = 943_000_000 + (uuid4().int % 1_000_000)
    sample_slug = f"sample-{uuid4().hex[:6]}"
    private_slug = f"priv-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", sample_slug): _fixture_repo("pallets", sample_slug, sha),
            ("pallets", private_slug): _fixture_repo("pallets", private_slug, sha),
        }
    )
    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient(scripted_reply="Sample answer [1].")
    anon_salt = f"anon-salt-{uuid4().hex}"
    anon_ip_hash = hash_client_ip(client_ip="testclient", salt=anon_salt)
    settings = _make_settings(db_url, max_anon_questions=1, ip_hash_salt=anon_salt)

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    sample_repo_id: UUID | None = None
    non_sample_repo_id: UUID | None = None
    previous_sample_id: UUID | None = None

    try:
        with session_factory() as sess:
            existing_sample = sess.scalar(select(Repository).where(Repository.is_sample.is_(True)))
            if existing_sample is not None:
                previous_sample_id = existing_sample.id
                existing_sample.is_sample = False
                sess.flush()

            sample_repo = Repository(
                owner_user_id=None,
                is_sample=True,
                chunking_strategy="ast",
                github_owner="pallets",
                github_name=sample_slug,
                default_branch="main",
                status=RepoStatus.QUEUED.value,
            )
            sess.add(sample_repo)
            sess.flush()
            sample_repo_id = sample_repo.id
            index_repository(
                sess,
                repo=sample_repo,
                github=github,
                embedder=embedder,
                embedding_model="gemini-embedding-001",
                commit_progress=True,
            )
            sess.commit()

        # Non-sample repo owned by another user.
        owner_client = _sign_in_client(
            settings=settings, github_id=uid_owner, github=github, embedder=embedder, llm=llm
        )
        non_sample_repo_id = UUID(
            owner_client.post(
                "/api/v1/repos",
                json={"url": f"pallets/{private_slug}"},
                headers=_CSRF_HEADERS,
            ).json()["repo"]["id"]
        )

        # Two anonymous browsers against the same app.
        app = _create_test_app(
            settings=settings,
            oauth=FakeGitHubOAuthClient(
                profile=OAuthUserProfile(github_id=uid_owner, username="unused")
            ),
            github=github,
            embedder=embedder,
            llm=llm,
        )
        anon1 = TestClient(app, raise_server_exceptions=False)
        anon2 = TestClient(app, raise_server_exceptions=False)

        # Anonymous cannot open a conversation on non-sample repo -> 404.
        assert (
            anon1.post(
                f"/api/v1/repos/{non_sample_repo_id}/conversations",
                headers=_CSRF_HEADERS,
            ).status_code
            == 404
        )

        # Anonymous visitor 1 creates conversation on sample repo and receives rag_session cookie.
        c1 = anon1.post(
            f"/api/v1/repos/{sample_repo_id}/conversations",
            headers=_CSRF_HEADERS,
        )
        assert c1.status_code == 201
        assert "rag_session" in c1.cookies
        conv1_id = c1.json()["id"]

        # Starter questions open on sample repo.
        assert anon1.get(f"/api/v1/repos/{sample_repo_id}/starter-questions").status_code == 200

        # Anonymous visitor 1 asks 1st question -> succeeds; 2nd exceeds per-IP limit (1) -> 429 quota_exceeded.
        ask1 = anon1.post(
            f"/api/v1/conversations/{conv1_id}/messages",
            json={"content": "How does auth work?"},
            headers=_CSRF_HEADERS,
        )
        assert ask1.status_code == 200
        assert _parse_sse(ask1.text)[-1][0] == "done"

        ask2 = anon1.post(
            f"/api/v1/conversations/{conv1_id}/messages",
            json={"content": "Second question over IP limit"},
            headers=_CSRF_HEADERS,
        )
        assert ask2.status_code == 429
        assert ask2.json()["error"]["code"] == "quota_exceeded"
        assert "Retry-After" in ask2.headers

        # Anonymous visitor 2 (different session cookie) gets 404 on visitor 1's sample conversation.
        assert anon2.get(f"/api/v1/conversations/{conv1_id}").status_code == 404
    finally:
        with session_factory() as sess:
            if sample_repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == sample_repo_id))
            if non_sample_repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == non_sample_repo_id))
            sess.execute(delete(UsageCounter).where(UsageCounter.subject_id == anon_ip_hash))
            sess.execute(delete(User).where(User.github_id == uid_owner))
            if previous_sample_id is not None:
                prev = sess.scalar(select(Repository).where(Repository.id == previous_sample_id))
                if prev is not None:
                    prev.is_sample = True
            sess.commit()
        engine.dispose()
