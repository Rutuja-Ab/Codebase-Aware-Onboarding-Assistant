"""Integration tests for Postgres hybrid retrieval, filters, and staged isolation."""

from sqlalchemy.orm import Session

from app.chunking.base import compute_content_hash
from app.models.chunk import Chunk
from app.models.enums import ChunkingMethod, ChunkState, JobStage, JobType, SourceType
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.repositories.chunks import (
    search_chunks_keyword,
    search_chunks_symbol,
    search_chunks_vector,
)
from app.repositories.jobs import create_job, start_job
from app.repositories.repositories import get_or_create_system_repository
from app.services.ingestion.pipeline import index_repository
from app.services.retrieval.service import retrieve_context


def test_searches_ignore_staged_chunks_and_apply_filters(db_session: Session) -> None:
    sha = "7" * 40
    embedder = FakeEmbeddingClient()
    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name="ret-filter",
        default_branch="main",
    )
    index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", "ret-filter"): FakeRepoFixture(
                    metadata=RepoMetadata("psf", "ret-filter", "main", False, 20, sha),
                    files={
                        "README.md": b"# Guide\nUse publish_staged_chunks carefully.\n",
                        "src/auth.py": b"def verify_session_token(token):\n    return True\n",
                        "src/other.py": b"def unrelated():\n    return 42\n",
                    },
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )

    # Add a staged chunk containing a unique secret marker that MUST never appear in search.
    job = create_job(db_session, repo_id=repo.id, job_type=JobType.INDEX_FULL)
    start_job(db_session, job=job, stage=JobStage.EMBED)
    staged_text = "# file: src/staged.py\ndef secret_staged_symbol():\n    return 0\n"
    staged_chunk = Chunk(
        repo_id=repo.id,
        job_id=job.id,
        state=ChunkState.STAGED.value,
        source_type=SourceType.CODE.value,
        chunk_index=0,
        chunking_method=ChunkingMethod.AST.value,
        text=staged_text,
        content_hash=compute_content_hash(
            staged_text,
            source_type="code",
            file_path="src/staged.py",
            chunking_method="ast",
            qualified_symbol_name="secret_staged_symbol",
        ),
        token_count=12,
        embedding=embedder.embed_query("secret_staged_symbol"),
        file_path="src/staged.py",
        language="python",
        symbol_name="secret_staged_symbol",
        qualified_symbol_name="secret_staged_symbol",
        symbol_kind="function",
        start_line=1,
        end_line=3,
        commit_sha=sha,
    )
    db_session.add(staged_chunk)
    db_session.flush()

    q_vec = embedder.embed_query("secret_staged_symbol")
    vec_hits = search_chunks_vector(db_session, repo_id=repo.id, query_embedding=q_vec, top_k=10)
    kw_hits = search_chunks_keyword(
        db_session, repo_id=repo.id, query_text="secret_staged_symbol", top_k=10
    )
    sym_hits = search_chunks_symbol(
        db_session, repo_id=repo.id, query_text="secret_staged_symbol", top_k=10
    )

    assert all(h.chunk.state == ChunkState.PUBLISHED.value for h in vec_hits)
    assert kw_hits == []
    assert sym_hits == []

    # Exact symbol query ranks verify_session_token first.
    auth_sym_hits = search_chunks_symbol(
        db_session,
        repo_id=repo.id,
        query_text="How does verify_session_token work?",
        top_k=5,
    )
    assert auth_sym_hits
    assert auth_sym_hits[0].chunk.qualified_symbol_name == "verify_session_token"

    # source_types and path_prefix filters work.
    doc_only = search_chunks_keyword(
        db_session,
        repo_id=repo.id,
        query_text="publish_staged_chunks",
        source_types=["doc"],
    )
    assert len(doc_only) == 1
    assert doc_only[0].chunk.file_path == "README.md"

    path_only = search_chunks_vector(
        db_session,
        repo_id=repo.id,
        query_embedding=q_vec,
        path_prefix="src/auth.py",
    )
    assert len(path_only) == 1
    assert path_only[0].chunk.file_path == "src/auth.py"


def test_retrieve_context_end_to_end_returns_bounded_handles(db_session: Session) -> None:
    sha = "8" * 40
    embedder = FakeEmbeddingClient()
    repo = get_or_create_system_repository(
        db_session,
        github_owner="psf",
        github_name="ret-e2e",
        default_branch="main",
    )
    index_repository(
        db_session,
        repo=repo,
        github=FakeGitHubClient(
            {
                ("psf", "ret-e2e"): FakeRepoFixture(
                    metadata=RepoMetadata("psf", "ret-e2e", "main", False, 20, sha),
                    files={
                        "README.md": b"# Auth\nSee verify_session_token in src/auth.py.\n",
                        "src/auth.py": b"def verify_session_token(token):\n    return True\n",
                    },
                )
            }
        ),
        embedder=embedder,
        embedding_model="gemini-embedding-001",
    )

    ctx = retrieve_context(
        db_session,
        repo_id=repo.id,
        query="How does verify_session_token work?",
        embedder=embedder,
        context_token_budget=500,
    )

    assert len(ctx.items) >= 1
    assert ctx.items[0].handle == 1
    assert ctx.items[0].chunk.qualified_symbol_name == "verify_session_token"
    assert ctx.total_tokens <= 500
    assert ctx.trace.intent == "structure"
