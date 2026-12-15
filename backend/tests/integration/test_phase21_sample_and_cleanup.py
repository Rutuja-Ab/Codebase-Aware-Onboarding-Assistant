"""Integration tests for Phase 21 sample seeding, anonymous journey, and retention cleanup."""

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.errors import ConflictError, ErrorCode
from app.core.security import hash_client_ip
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.chunk import Chunk
from app.models.conversation import Conversation
from app.models.enums import ChunkingMethod, ChunkState, JobStatus, JobType, RepoStatus, SourceType
from app.models.job import Job
from app.models.message import Message
from app.models.repository import Repository
from app.models.session import Session as SessionModel
from app.models.usage_counter import UsageCounter
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.llm.fake import FakeLLMClient
from app.repositories.jobs import create_job
from app.repositories.repositories import get_sample_repository
from app.services.repos.maintenance import run_retention_cleanup, seed_sample_repository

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


def test_seed_sample_is_idempotent_supports_enqueue_only_and_replace(
    db_session: Session,
) -> None:
    existing = get_sample_repository(db_session)
    if existing is not None:
        existing.is_sample = False
        db_session.flush()

    sha1 = "1" * 40
    sha2 = "2" * 40
    slug1 = f"seed-a-{uuid4().hex[:6]}"
    slug2 = f"seed-b-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", slug1): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug1, "main", False, 20, sha1),
                files={"app.py": b"def hello():\n    return 'world'\n"},
            ),
            ("pallets", slug2): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug2, "main", False, 20, sha2),
                files={"other.py": b"def alt():\n    return 2\n"},
            ),
        }
    )
    embedder = FakeEmbeddingClient()

    # 1. Enqueue-only creates sample repo and one queued job; repeating returns already_queued.
    enq1 = seed_sample_repository(
        db_session,
        github_url=f"https://github.com/pallets/{slug1}",
        github=github,
        embedder=None,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
        enqueue_only=True,
    )
    assert enq1.action == "enqueued"
    assert enq1.job_id is not None

    enq2 = seed_sample_repository(
        db_session,
        github_url=f"https://github.com/pallets/{slug1}",
        github=github,
        embedder=None,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
        enqueue_only=True,
    )
    assert enq2.action == "already_queued"

    # 2. Inline seed indexes and publishes chunks; repeating is idempotent (already_ready).
    indexed = seed_sample_repository(
        db_session,
        github_url=f"https://github.com/pallets/{slug1}",
        github=github,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
    )
    assert indexed.action == "indexed"
    assert indexed.chunks_published >= 1

    idempotent = seed_sample_repository(
        db_session,
        github_url=f"https://github.com/pallets/{slug1}",
        github=github,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
    )
    assert idempotent.action == "already_ready"
    assert idempotent.repo_id == indexed.repo_id

    # 3. Different URL without --replace raises ConflictError; with --replace switches sample repo.
    with pytest.raises(ConflictError) as exc_info:
        seed_sample_repository(
            db_session,
            github_url=f"https://github.com/pallets/{slug2}",
            github=github,
            embedder=embedder,
            embedding_model="gemini-embedding-001",
            embedding_dim=768,
        )
    assert exc_info.value.code == ErrorCode.REPO_ALREADY_ADDED

    replaced = seed_sample_repository(
        db_session,
        github_url=f"https://github.com/pallets/{slug2}",
        github=github,
        embedder=embedder,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
        replace=True,
    )
    assert replaced.action == "indexed"
    assert replaced.repo_slug == f"pallets/{slug2}"
    assert get_sample_repository(db_session).id == UUID(replaced.repo_id)  # type: ignore[union-attr]


def test_anonymous_sample_journey_restrictions_and_ip_quota_survives_cookie_clear() -> None:
    db_url = _db_url()
    sha = "a" * 40
    sample_slug = f"anon-sample-{uuid4().hex[:6]}"
    anon_salt = f"phase21-salt-{uuid4().hex}"
    anon_ip_hash = hash_client_ip(client_ip="testclient", salt=anon_salt)

    github = FakeGitHubClient(
        {
            ("pallets", sample_slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", sample_slug, "main", False, 24, sha),
                files={
                    "src/main.py": b"def main():\n    return 'ok'\n",
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()
    llm = FakeLLMClient(scripted_reply="Grounded sample response [1].")

    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": anon_salt,
            "MAX_ANON_QUESTIONS_PER_IP_PER_DAY": "1",
            "RATE_LIMIT_AUTH_PER_MIN": "100",
            "RATE_LIMIT_EXPENSIVE_PER_MIN": "100",
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )

    engine = create_db_engine(db_url)
    SessionFactory = create_session_factory(engine)
    sample_repo_id: UUID | None = None
    previous_sample_id: UUID | None = None

    try:
        with SessionFactory() as sess:
            prev = get_sample_repository(sess)
            if prev is not None:
                previous_sample_id = prev.id
                prev.is_sample = False
                sess.flush()

            seeded = seed_sample_repository(
                sess,
                github_url=f"https://github.com/pallets/{sample_slug}",
                github=github,
                embedder=embedder,
                embedding_model="gemini-embedding-001",
                embedding_dim=768,
            )
            sample_repo_id = UUID(seeded.repo_id)
            sess.commit()

        app = create_app(
            settings=settings,
            github_client=github,
            embedding_client=embedder,
            llm_client=llm,
        )
        client = TestClient(app, raise_server_exceptions=False)

        # 1. Anonymous visitor can read /sample and inspect files/chunks
        sample_resp = client.get("/api/v1/sample")
        assert sample_resp.status_code == 200
        assert sample_resp.json()["id"] == str(sample_repo_id)

        assert client.get(f"/api/v1/repos/{sample_repo_id}/files").status_code == 200
        assert (
            client.get(
                f"/api/v1/repos/{sample_repo_id}/files/chunks",
                params={"path": "src/main.py"},
            ).status_code
            == 200
        )

        # 2. Anonymous visitor CANNOT access owner-only mutations (guides, reindex, delete)
        assert (
            client.post(f"/api/v1/repos/{sample_repo_id}/guides", headers=_CSRF_HEADERS).status_code
            == 401
        )
        assert client.get(f"/api/v1/repos/{sample_repo_id}/guides").status_code == 401
        assert (
            client.post(
                f"/api/v1/repos/{sample_repo_id}/reindex", headers=_CSRF_HEADERS
            ).status_code
            == 401
        )
        assert (
            client.delete(f"/api/v1/repos/{sample_repo_id}", headers=_CSRF_HEADERS).status_code
            == 401
        )

        # 3. Anonymous asks 1 question on sample repo -> succeeds and consumes daily IP quota (1/1)
        conv1 = client.post(
            f"/api/v1/repos/{sample_repo_id}/conversations", headers=_CSRF_HEADERS
        )
        assert conv1.status_code == 201
        conv1_id = conv1.json()["id"]
        msg1 = client.post(
            f"/api/v1/conversations/{conv1_id}/messages",
            json={"content": "What does main do?"},
            headers=_CSRF_HEADERS,
        )
        assert msg1.status_code == 200

        # 4. Clearing cookies & opening a fresh anonymous session still enforces IP quota -> 429
        client.cookies.clear()
        conv2 = client.post(
            f"/api/v1/repos/{sample_repo_id}/conversations", headers=_CSRF_HEADERS
        )
        assert conv2.status_code == 201
        conv2_id = conv2.json()["id"]
        msg2 = client.post(
            f"/api/v1/conversations/{conv2_id}/messages",
            json={"content": "Can I bypass quota by clearing cookies?"},
            headers=_CSRF_HEADERS,
        )
        assert msg2.status_code == 429
        assert msg2.json()["error"]["code"] == ErrorCode.QUOTA_EXCEEDED.value
    finally:
        with SessionFactory() as sess:
            if sample_repo_id is not None:
                sess.execute(delete(Repository).where(Repository.id == sample_repo_id))
            sess.execute(delete(UsageCounter).where(UsageCounter.subject_id == anon_ip_hash))
            if previous_sample_id is not None:
                prev = sess.scalar(select(Repository).where(Repository.id == previous_sample_id))
                if prev is not None:
                    prev.is_sample = True
            sess.commit()
        engine.dispose()


def test_retention_cleanup_purges_only_expired_rows(db_session: Session) -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)

    # Repo A has 3 jobs (all >30d old): newest MUST be kept; older 2 purged.
    repo_a = Repository(
        owner_user_id=None,
        is_sample=False,
        chunking_strategy="ast",
        github_owner="psf",
        github_name=f"cleanup-a-{uuid4().hex[:6]}",
        default_branch="main",
        status=RepoStatus.READY.value,
        indexed_sha="1" * 40,
        embedding_model="gemini-embedding-001",
        embedding_dim=768,
        last_indexed_at=now - timedelta(days=31),
        files_indexed=1,
        chunks_published=1,
    )
    # Repo B has only 1 job (>30d old) plus 1 active running job -> both kept.
    repo_b = Repository(
        owner_user_id=None,
        is_sample=False,
        chunking_strategy="ast",
        github_owner="psf",
        github_name=f"cleanup-b-{uuid4().hex[:6]}",
        default_branch="main",
        status=RepoStatus.INDEXING.value,
    )
    db_session.add_all([repo_a, repo_b])
    db_session.flush()

    # Sessions: 1 expired anonymous session (with conversation+message), 1 active anonymous session.
    expired_sess = SessionModel(
        token_hash=uuid4().bytes + uuid4().bytes,
        user_id=None,
        created_at=now - timedelta(hours=30),
        last_seen_at=now - timedelta(hours=25),
        expires_at=now - timedelta(hours=1),
    )
    active_sess = SessionModel(
        token_hash=uuid4().bytes + uuid4().bytes,
        user_id=None,
        created_at=now - timedelta(hours=2),
        last_seen_at=now - timedelta(minutes=10),
        expires_at=now + timedelta(hours=22),
    )
    db_session.add_all([expired_sess, active_sess])
    db_session.flush()

    expired_conv = Conversation(repo_id=repo_a.id, user_id=None, session_id=expired_sess.id)
    active_conv = Conversation(repo_id=repo_a.id, user_id=None, session_id=active_sess.id)
    db_session.add_all([expired_conv, active_conv])
    db_session.flush()
    db_session.add(
        Message(
            conversation_id=expired_conv.id,
            role="user",
            content="Expired anon question",
            status="complete",
        )
    )

    # Usage counters: 1 older than 7 days, 1 within 7 days.
    old_counter = UsageCounter(
        subject_type="ip",
        subject_id=f"old-{uuid4().hex}",
        limit_type="question",
        day=(now - timedelta(days=10)).date(),
        count=3,
    )
    fresh_counter = UsageCounter(
        subject_type="ip",
        subject_id=f"fresh-{uuid4().hex}",
        limit_type="question",
        day=(now - timedelta(days=2)).date(),
        count=1,
    )
    db_session.add_all([old_counter, fresh_counter])

    # Jobs for repo_a: 40d succeeded (purge), 35d failed (purge), 32d succeeded (newest -> KEEP).
    job_a_old1 = create_job(db_session, repo_id=repo_a.id, job_type=JobType.INDEX_FULL)
    job_a_old1.status = JobStatus.SUCCEEDED.value
    job_a_old1.created_at = now - timedelta(days=40)

    job_a_old2 = create_job(db_session, repo_id=repo_a.id, job_type=JobType.INDEX_INCREMENTAL)
    job_a_old2.status = JobStatus.FAILED.value
    job_a_old2.created_at = now - timedelta(days=35)

    job_a_newest = create_job(db_session, repo_id=repo_a.id, job_type=JobType.INDEX_INCREMENTAL)
    job_a_newest.status = JobStatus.SUCCEEDED.value
    job_a_newest.created_at = now - timedelta(days=32)

    # Jobs for repo_b: 40d failed (oldest) + active running job with fresh lease.
    job_b_old = create_job(db_session, repo_id=repo_b.id, job_type=JobType.INDEX_FULL)
    job_b_old.status = JobStatus.FAILED.value
    job_b_old.created_at = now - timedelta(days=40)

    job_b_active = create_job(db_session, repo_id=repo_b.id, job_type=JobType.INDEX_FULL)
    job_b_active.status = JobStatus.RUNNING.value
    job_b_active.created_at = now - timedelta(minutes=5)
    job_b_active.lease_expires_at = now + timedelta(minutes=5)

    db_session.flush()

    # Chunks: repo_a published (KEEP), job_a_old2 orphan staged (PURGE), job_b active (KEEP).
    pub_chunk = Chunk(
        repo_id=repo_a.id,
        job_id=None,
        state=ChunkState.PUBLISHED.value,
        source_type=SourceType.CODE.value,
        chunk_index=0,
        chunking_method=ChunkingMethod.AST.value,
        text="def kept(): pass",
        content_hash=uuid4().bytes,
        token_count=4,
        embedding=[0.01] * 768,
        file_path="kept.py",
        start_line=1,
        end_line=1,
    )
    orphan_staged = Chunk(
        repo_id=repo_a.id,
        job_id=job_a_old2.id,
        state=ChunkState.STAGED.value,
        source_type=SourceType.CODE.value,
        chunk_index=0,
        chunking_method=ChunkingMethod.AST.value,
        text="def orphan(): pass",
        content_hash=uuid4().bytes,
        token_count=4,
        embedding=None,
        file_path="orphan.py",
        start_line=1,
        end_line=1,
    )
    active_staged = Chunk(
        repo_id=repo_b.id,
        job_id=job_b_active.id,
        state=ChunkState.STAGED.value,
        source_type=SourceType.CODE.value,
        chunk_index=0,
        chunking_method=ChunkingMethod.AST.value,
        text="def active(): pass",
        content_hash=uuid4().bytes,
        token_count=4,
        embedding=None,
        file_path="active.py",
        start_line=1,
        end_line=1,
    )
    db_session.add_all([pub_chunk, orphan_staged, active_staged])
    db_session.flush()

    expired_sess_id = expired_sess.id
    active_sess_id = active_sess.id
    expired_conv_id = expired_conv.id
    active_conv_id = active_conv.id
    old_subject_id = old_counter.subject_id
    fresh_subject_id = fresh_counter.subject_id
    job_a_old1_id = job_a_old1.id
    job_a_old2_id = job_a_old2.id
    job_a_newest_id = job_a_newest.id
    job_b_old_id = job_b_old.id
    job_b_active_id = job_b_active.id
    pub_chunk_id = pub_chunk.id
    orphan_staged_id = orphan_staged.id
    active_staged_id = active_staged.id

    summary = run_retention_cleanup(db_session, now=now)
    db_session.expire_all()

    assert summary.expired_sessions >= 1
    assert summary.old_usage_counters >= 1
    assert summary.orphan_staged_chunks >= 1
    assert summary.old_jobs >= 3

    # Verify exact rows kept vs deleted
    assert (
        db_session.scalar(select(SessionModel.id).where(SessionModel.id == expired_sess_id))
        is None
    )
    assert (
        db_session.scalar(select(Conversation.id).where(Conversation.id == expired_conv_id))
        is None
    )
    assert (
        db_session.scalar(select(SessionModel.id).where(SessionModel.id == active_sess_id))
        is not None
    )
    assert (
        db_session.scalar(select(Conversation.id).where(Conversation.id == active_conv_id))
        is not None
    )

    assert (
        db_session.scalar(
            select(UsageCounter).where(UsageCounter.subject_id == old_subject_id)
        )
        is None
    )
    assert (
        db_session.scalar(
            select(UsageCounter).where(UsageCounter.subject_id == fresh_subject_id)
        )
        is not None
    )

    assert db_session.scalar(select(Job.id).where(Job.id == job_a_old1_id)) is None
    assert db_session.scalar(select(Job.id).where(Job.id == job_a_old2_id)) is None
    assert db_session.scalar(select(Job.id).where(Job.id == job_a_newest_id)) is not None
    assert db_session.scalar(select(Job.id).where(Job.id == job_b_old_id)) is None
    assert db_session.scalar(select(Job.id).where(Job.id == job_b_active_id)) is not None

    assert db_session.scalar(select(Chunk.id).where(Chunk.id == orphan_staged_id)) is None
    assert db_session.scalar(select(Chunk.id).where(Chunk.id == pub_chunk_id)) is not None
    assert db_session.scalar(select(Chunk.id).where(Chunk.id == active_staged_id)) is not None
