"""Integration tests for Phase 20 Chunk Inspector endpoints (/files and /files/chunks)."""

import os
from datetime import UTC, datetime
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
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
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


def _sign_in_client(*, db_url: str, github_id: int, github: FakeGitHubClient) -> TestClient:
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
        profile=OAuthUserProfile(github_id=github_id, username=f"inspector-user-{github_id}")
    )
    client = TestClient(
        create_app(settings=settings, oauth_client=oauth, github_client=github),
        raise_server_exceptions=False,
    )
    login = client.get("/api/v1/auth/github/login", follow_redirects=False)
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    client.get(f"/api/v1/auth/github/callback?code=c&state={state}", follow_redirects=False)
    return client


def _insert_extra_chunk(
    db: Session,
    *,
    repo_id: UUID,
    job_id: UUID | None,
    state: ChunkState,
    source_type: SourceType,
    chunk_index: int,
    chunking_method: ChunkingMethod,
    file_path: str | None,
    language: str | None,
    text: str,
    symbol_name: str | None = None,
    commit_sha: str | None = None,
) -> None:
    db.add(
        Chunk(
            repo_id=repo_id,
            job_id=job_id,
            state=state.value,
            source_type=source_type.value,
            chunk_index=chunk_index,
            chunking_method=chunking_method.value,
            text=text,
            content_hash=uuid4().bytes,
            token_count=max(1, len(text.split())),
            embedding=[0.01] * 768 if state == ChunkState.PUBLISHED else None,
            file_path=file_path,
            language=language,
            symbol_name=symbol_name,
            qualified_symbol_name=symbol_name,
            symbol_kind="function" if symbol_name else None,
            start_line=1 if file_path else None,
            end_line=2 if file_path else None,
            commit_sha=commit_sha,
        )
    )


def test_inspector_files_and_chunks_filters_pagination_auth_and_safe_fields() -> None:
    db_url = _db_url()
    sha = "e" * 40
    uid_a = 970_000_000 + (uuid4().int % 1_000_000)
    uid_b = 971_000_000 + (uuid4().int % 1_000_000)
    slug = f"inspector-repo-{uuid4().hex[:6]}"
    sample_slug = f"inspector-sample-{uuid4().hex[:6]}"

    github = FakeGitHubClient(
        {
            ("pallets", slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", slug, "main", False, 64, sha),
                files={
                    "docs/readme.md": b"# Demo\nArchitecture notes.\n",
                    "src/app.py": (
                        b"def greet(name):\n    return f'hi {name}'\n\n"
                        b"def bye():\n    return 'bye'\n"
                    ),
                    "src/broken.py": b"def syntax_error(:\n    pass\n",
                    "include/widget.hpp": (
                        b"namespace ui {\n"
                        b"class Widget {\npublic:\n    int width() const;\n};\n"
                        b"}\n"
                    ),
                },
            ),
            ("pallets", sample_slug): FakeRepoFixture(
                metadata=RepoMetadata("pallets", sample_slug, "main", False, 32, sha),
                files={"sample.py": b"def demo():\n    return 1\n"},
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
    sample_repo_id: UUID | None = None
    previous_sample_id: UUID | None = None

    try:
        created = client_a.post(
            "/api/v1/repos",
            json={"url": f"https://github.com/pallets/{slug}"},
            headers=_CSRF_HEADERS,
        )
        assert created.status_code == 202
        repo_id = created.json()["repo"]["id"]
        repo_uuid = UUID(repo_id)

        res = process_next_queued_job(
            SessionFactory,
            worker_id="inspector-worker",
            github=github,
            embedder=FakeEmbeddingClient(),
            embedding_model="gemini-embedding-001",
        )
        assert res is not None and res.status == JobStatus.SUCCEEDED.value

        # Add mixed fallback chunk on widget.hpp, plus an excluded commit & staged file.
        with SessionFactory() as db:
            _insert_extra_chunk(
                db,
                repo_id=repo_uuid,
                job_id=None,
                state=ChunkState.PUBLISHED,
                source_type=SourceType.CODE,
                chunk_index=99,
                chunking_method=ChunkingMethod.FALLBACK,
                file_path="include/widget.hpp",
                language="cpp",
                text="// macro region fallback",
            )
            _insert_extra_chunk(
                db,
                repo_id=repo_uuid,
                job_id=None,
                state=ChunkState.PUBLISHED,
                source_type=SourceType.COMMIT,
                chunk_index=0,
                chunking_method=ChunkingMethod.RECORD,
                file_path=None,
                language=None,
                text="commit abcdef",
                commit_sha=sha,
            )
            staged_job = Job(
                repo_id=repo_uuid,
                type=JobType.INDEX_INCREMENTAL.value,
                max_attempts=3,
                status=JobStatus.QUEUED.value,
            )
            db.add(staged_job)
            db.flush()
            _insert_extra_chunk(
                db,
                repo_id=repo_uuid,
                job_id=staged_job.id,
                state=ChunkState.STAGED,
                source_type=SourceType.CODE,
                chunk_index=0,
                chunking_method=ChunkingMethod.AST,
                file_path="src/uncommitted_staged.py",
                language="python",
                text="def hidden(): pass",
                symbol_name="hidden",
            )

            # Temporarily seed a public sample repo with one published chunk.
            existing_sample = db.scalar(select(Repository).where(Repository.is_sample.is_(True)))
            if existing_sample is not None:
                previous_sample_id = existing_sample.id
                existing_sample.is_sample = False
                db.flush()

            sample_repo = Repository(
                owner_user_id=None,
                is_sample=True,
                chunking_strategy="ast",
                github_owner="pallets",
                github_name=sample_slug,
                default_branch="main",
                status=RepoStatus.READY.value,
                indexed_sha=sha,
                embedding_model="gemini-embedding-001",
                embedding_dim=768,
                last_indexed_at=datetime.now(UTC),
                files_indexed=1,
                chunks_published=1,
            )
            db.add(sample_repo)
            db.flush()
            sample_repo_id = sample_repo.id
            _insert_extra_chunk(
                db,
                repo_id=sample_repo.id,
                job_id=None,
                state=ChunkState.PUBLISHED,
                source_type=SourceType.CODE,
                chunk_index=0,
                chunking_method=ChunkingMethod.AST,
                file_path="sample.py",
                language="python",
                text="def demo():\n    return 1",
                symbol_name="demo",
            )
            db.commit()

        # 1. Auth gates: non-owner/anon get 404 on owned repo; anon gets 200 on sample repo.
        assert client_b.get(f"/api/v1/repos/{repo_id}/files").status_code == 404
        assert (
            client_b.get(f"/api/v1/repos/{repo_id}/files/chunks?path=src/app.py").status_code
            == 404
        )
        assert anon_client.get(f"/api/v1/repos/{repo_id}/files").status_code == 404
        assert (
            anon_client.get(f"/api/v1/repos/{repo_id}/files/chunks?path=src/app.py").status_code
            == 404
        )

        anon_sample_files = anon_client.get(f"/api/v1/repos/{sample_repo_id}/files")
        assert anon_sample_files.status_code == 200
        assert [f["path"] for f in anon_sample_files.json()["items"]] == ["sample.py"]
        anon_sample_chunks = anon_client.get(
            f"/api/v1/repos/{sample_repo_id}/files/chunks", params={"path": "sample.py"}
        )
        assert anon_sample_chunks.status_code == 200
        assert anon_sample_chunks.json()["items"][0]["symbol_name"] == "demo"

        # 2. Full file list: sorted by path, staged/commit excluded, summary counts accurate.
        all_files = client_a.get(f"/api/v1/repos/{repo_id}/files")
        assert all_files.status_code == 200
        payload = all_files.json()
        assert [f["path"] for f in payload["items"]] == [
            "docs/readme.md",
            "include/widget.hpp",
            "src/app.py",
            "src/broken.py",
        ]
        by_path = {f["path"]: f for f in payload["items"]}
        assert by_path["docs/readme.md"]["chunking_method"] == "heading"
        assert by_path["src/app.py"]["chunking_method"] == "ast"
        assert by_path["src/broken.py"]["chunking_method"] == "fallback"
        assert by_path["include/widget.hpp"]["chunking_method"] == "mixed"
        # Summary: 1 AST file (src/app.py), 2 fallback/mixed (broken.py, widget.hpp).
        assert payload["summary"] == {"ast_files": 1, "fallback_files": 2}

        # 3. Cursor pagination
        p1 = client_a.get(f"/api/v1/repos/{repo_id}/files", params={"limit": 2}).json()
        assert [f["path"] for f in p1["items"]] == ["docs/readme.md", "include/widget.hpp"]
        assert p1["next_cursor"] is not None
        p2 = client_a.get(
            f"/api/v1/repos/{repo_id}/files",
            params={"limit": 2, "cursor": p1["next_cursor"]},
        ).json()
        assert [f["path"] for f in p2["items"]] == ["src/app.py", "src/broken.py"]
        assert p2["next_cursor"] is None

        # 4. Filters (path_prefix, language, method) + repo-wide summary preserved
        filtered_src = client_a.get(
            f"/api/v1/repos/{repo_id}/files",
            params={"path_prefix": "src/", "language": "python", "method": "ast"},
        ).json()
        assert [f["path"] for f in filtered_src["items"]] == ["src/app.py"]
        assert filtered_src["summary"] == {"ast_files": 1, "fallback_files": 2}

        filtered_mixed = client_a.get(
            f"/api/v1/repos/{repo_id}/files", params={"method": "mixed"}
        ).json()
        assert [f["path"] for f in filtered_mixed["items"]] == ["include/widget.hpp"]

        # 5. Chunks for one file: ordered, no embedding / content_hash / search_vector exposed
        chunks_resp = client_a.get(
            f"/api/v1/repos/{repo_id}/files/chunks", params={"path": "src/app.py"}
        )
        assert chunks_resp.status_code == 200
        chunks_data = chunks_resp.json()
        assert chunks_data["path"] == "src/app.py"
        assert len(chunks_data["items"]) >= 1
        indices = [c["chunk_index"] for c in chunks_data["items"]]
        assert indices == sorted(indices)
        forbidden_keys = {"embedding", "content_hash", "search_vector"}
        for item in chunks_data["items"]:
            assert forbidden_keys.isdisjoint(item.keys())

        # 6. Validation errors & missing files
        bad_prefix = client_a.get(
            f"/api/v1/repos/{repo_id}/files", params={"path_prefix": "../secrets"}
        )
        assert bad_prefix.status_code == 422
        assert bad_prefix.json()["error"]["code"] == ErrorCode.VALIDATION_ERROR.value

        bad_path = client_a.get(
            f"/api/v1/repos/{repo_id}/files/chunks", params={"path": "src\\app.py"}
        )
        assert bad_path.status_code == 422
        assert bad_path.json()["error"]["code"] == ErrorCode.VALIDATION_ERROR.value

        missing_file = client_a.get(
            f"/api/v1/repos/{repo_id}/files/chunks", params={"path": "does/not/exist.py"}
        )
        assert missing_file.status_code == 404
    finally:
        with SessionFactory() as db:
            if sample_repo_id is not None:
                db.execute(delete(Repository).where(Repository.id == sample_repo_id))
            if previous_sample_id is not None:
                prev = db.get(Repository, previous_sample_id)
                if prev is not None:
                    prev.is_sample = True
            if repo_id is not None:
                db.execute(delete(Repository).where(Repository.id == UUID(repo_id)))
            db.execute(delete(User).where(User.github_id.in_([uid_a, uid_b])))
            db.commit()
        engine.dispose()
