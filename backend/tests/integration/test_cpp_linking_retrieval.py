"""Integration tests for C++ indexing, macro fallback warnings, and decl/def retrieval linking."""

from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.chunk import Chunk
from app.models.enums import ChunkingStrategy, ChunkState, JobStatus
from app.models.job import Job
from app.models.repository import Repository
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.services.ingestion.pipeline import index_repository
from app.services.retrieval.service import retrieve_context


def test_cpp_indexing_and_header_impl_linking_in_retrieval(db_session: Session) -> None:
    sha = "e" * 40
    repo_slug = f"cpp-demo-{uuid4().hex[:6]}"
    github = FakeGitHubClient(
        {
            ("demo", repo_slug): FakeRepoFixture(
                metadata=RepoMetadata("demo", repo_slug, "main", False, 64, sha),
                files={
                    "include/verifier.hpp": (
                        b"#pragma once\n"
                        b"#include <string>\n\n"
                        b"namespace auth {\n\n"
                        b"class Verifier {\n"
                        b"public:\n"
                        b"    bool verify_signature(const std::string& token) const;\n"
                        b"};\n\n"
                        b"int hash_token(const std::string& token);\n\n"
                        b"}\n"
                    ),
                    "src/verifier.cpp": (
                        b'#include "verifier.hpp"\n\n'
                        b"namespace auth {\n\n"
                        b"bool Verifier::verify_signature(const std::string& token) const {\n"
                        b'    return token.rfind("sig_", 0) == 0;\n'
                        b"}\n\n"
                        b"int hash_token(const std::string& token) {\n"
                        b"    return static_cast<int>(token.size()) * 31;\n"
                        b"}\n\n"
                        b"}\n"
                    ),
                    "src/broken_macro.cpp": b"UNPARSEABLE_MACRO( ??? ;;; {{{\n",
                },
            )
        }
    )
    embedder = FakeEmbeddingClient()

    repo = Repository(
        owner_user_id=None,
        is_sample=False,
        chunking_strategy=ChunkingStrategy.AST.value,
        github_owner="demo",
        github_name=repo_slug,
        default_branch="main",
        status="queued",
    )
    db_session.add(repo)
    db_session.flush()

    result = index_repository(
        db_session,
        repo=repo,
        github=github,
        embedder=embedder,
        embedding_model="fake-embedding-001",
        chunk_max_tokens=512,
        cpp_extensions=(".hpp", ".cpp"),
    )
    assert result.status == JobStatus.SUCCEEDED.value
    assert result.warnings_count >= 1

    job = db_session.scalar(select(Job).where(Job.repo_id == repo.id))
    assert job is not None
    assert any(w["path"] == "src/broken_macro.cpp" for w in job.warnings)

    published = list(
        db_session.scalars(
            select(Chunk).where(
                Chunk.repo_id == repo.id,
                Chunk.state == ChunkState.PUBLISHED.value,
            )
        ).all()
    )
    assert any(
        c.file_path == "include/verifier.hpp" and c.chunking_method == "ast" for c in published
    )
    assert any(
        c.file_path == "src/verifier.cpp"
        and c.qualified_symbol_name == "auth::Verifier::verify_signature"
        for c in published
    )
    assert any(
        c.file_path == "src/broken_macro.cpp" and c.chunking_method == "fallback"
        for c in published
    )

    # Free function linking: querying hash_token fetches both .cpp definition & .hpp declaration.
    free_ctx = retrieve_context(
        db_session,
        repo_id=repo.id,
        query="How does auth::hash_token compute the hash?",
        embedder=embedder,
        top_k_vector=2,
        top_k_keyword=2,
        top_k_symbol=2,
    )
    free_paths = {item.chunk.file_path for item in free_ctx.items}
    assert "include/verifier.hpp" in free_paths
    assert "src/verifier.cpp" in free_paths

    # Member method <-> header class linking: querying verify_signature surfaces both files.
    member_ctx = retrieve_context(
        db_session,
        repo_id=repo.id,
        query="Where is auth::Verifier::verify_signature implemented?",
        embedder=embedder,
        top_k_vector=1,
        top_k_keyword=1,
        top_k_symbol=1,
    )
    member_paths = {item.chunk.file_path for item in member_ctx.items}
    assert "src/verifier.cpp" in member_paths
    assert "include/verifier.hpp" in member_paths
