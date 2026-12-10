"""Create lean Phase 2 schema: extensions, users, repositories, jobs, chunks.

Revision ID: 0001_lean_core_schema
Revises:
Create Date: 2026-12-10
"""

import os
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

from app.core.config import DEFAULT_EMBEDDING_DIM

revision: str = "0001_lean_core_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _configured_embedding_dim() -> int:
    raw = os.environ.get("EMBEDDING_DIM", str(DEFAULT_EMBEDDING_DIM))
    dim = int(raw)
    if dim <= 0:
        raise ValueError("EMBEDDING_DIM must be positive")
    return dim


def upgrade() -> None:
    embedding_dim = _configured_embedding_dim()

    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("github_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("github_id", name=op.f("uq_users_github_id")),
    )

    op.create_table(
        "repositories",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "is_sample",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "chunking_strategy",
            sa.Text(),
            server_default=sa.text("'ast'"),
            nullable=False,
        ),
        sa.Column("github_owner", sa.Text(), nullable=False),
        sa.Column("github_name", sa.Text(), nullable=False),
        sa.Column("default_branch", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("indexed_sha", sa.Text(), nullable=True),
        sa.Column("embedding_model", sa.Text(), nullable=True),
        sa.Column("embedding_dim", sa.Integer(), nullable=True),
        sa.Column("files_indexed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("chunks_published", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("commits_indexed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("issues_indexed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "chunking_strategy IN ('ast', 'naive')",
            name=op.f("ck_repositories_chunking_strategy"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'indexing', 'ready', 'failed')",
            name=op.f("ck_repositories_status"),
        ),
        sa.CheckConstraint(
            "indexed_sha IS NULL OR indexed_sha ~ '^[0-9a-f]{40}$'",
            name=op.f("ck_repositories_indexed_sha_hex"),
        ),
        sa.CheckConstraint(
            "embedding_dim IS NULL OR embedding_dim > 0",
            name=op.f("ck_repositories_embedding_dim_positive"),
        ),
        sa.CheckConstraint(
            "files_indexed >= 0",
            name=op.f("ck_repositories_files_indexed_nonneg"),
        ),
        sa.CheckConstraint(
            "chunks_published >= 0",
            name=op.f("ck_repositories_chunks_published_nonneg"),
        ),
        sa.CheckConstraint(
            "commits_indexed >= 0",
            name=op.f("ck_repositories_commits_indexed_nonneg"),
        ),
        sa.CheckConstraint(
            "issues_indexed >= 0",
            name=op.f("ck_repositories_issues_indexed_nonneg"),
        ),
        sa.CheckConstraint(
            "NOT is_sample OR owner_user_id IS NULL",
            name=op.f("ck_repositories_sample_has_null_owner"),
        ),
        sa.CheckConstraint(
            "chunking_strategy <> 'naive' OR (owner_user_id IS NULL AND NOT is_sample)",
            name=op.f("ck_repositories_naive_is_system_non_sample"),
        ),
        sa.CheckConstraint(
            "status <> 'ready' OR ("
            "indexed_sha IS NOT NULL AND embedding_model IS NOT NULL AND embedding_dim IS NOT NULL"
            ")",
            name=op.f("ck_repositories_ready_requires_index_metadata"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_repositories_owner_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repositories")),
    )
    op.create_index(
        "repos_owner_name_uk",
        "repositories",
        [
            "owner_user_id",
            sa.text("lower(github_owner)"),
            sa.text("lower(github_name)"),
            "chunking_strategy",
        ],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "repos_one_sample",
        "repositories",
        ["is_sample"],
        unique=True,
        postgresql_where=sa.text("is_sample = true"),
    )
    op.create_index(
        "repos_owner_list",
        "repositories",
        ["owner_user_id", sa.text("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "jobs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("progress_done", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("progress_total", sa.Integer(), nullable=True),
        sa.Column("target_sha", sa.Text(), nullable=True),
        sa.Column(
            "warnings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "run_after",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "type IN ('index_full', 'index_incremental', 'guide')",
            name=op.f("ck_jobs_type"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_jobs_status"),
        ),
        sa.CheckConstraint(
            "stage IS NULL OR stage IN ('fetch', 'chunk', 'embed', 'publish', 'guide')",
            name=op.f("ck_jobs_stage"),
        ),
        sa.CheckConstraint("progress_done >= 0", name=op.f("ck_jobs_progress_done_nonneg")),
        sa.CheckConstraint(
            "progress_total IS NULL OR progress_total >= 0",
            name=op.f("ck_jobs_progress_total_nonneg"),
        ),
        sa.CheckConstraint(
            "target_sha IS NULL OR target_sha ~ '^[0-9a-f]{40}$'",
            name=op.f("ck_jobs_target_sha_hex"),
        ),
        sa.CheckConstraint("attempt >= 0", name=op.f("ck_jobs_attempt_nonneg")),
        sa.CheckConstraint("max_attempts > 0", name=op.f("ck_jobs_max_attempts_positive")),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_jobs_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_jobs")),
    )
    op.create_index(
        "jobs_one_active_per_repo",
        "jobs",
        ["repo_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_index(
        "jobs_claim",
        "jobs",
        ["run_after", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index(
        "jobs_lease",
        "jobs",
        ["lease_expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "jobs_by_repo",
        "jobs",
        ["repo_id", sa.text("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "chunks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("repo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("chunking_method", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.LargeBinary(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(embedding_dim), nullable=True),
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('simple', coalesce(text, '') || ' ' || "
                "coalesce(qualified_symbol_name, '') || ' ' || coalesce(file_path, ''))",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("file_path", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("symbol_name", sa.Text(), nullable=True),
        sa.Column("qualified_symbol_name", sa.Text(), nullable=True),
        sa.Column("symbol_kind", sa.Text(), nullable=True),
        sa.Column("parent_symbol", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("commit_sha", sa.Text(), nullable=True),
        sa.Column("issue_number", sa.Integer(), nullable=True),
        sa.Column("item_state", sa.Text(), nullable=True),
        sa.Column("labels", postgresql.ARRAY(sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("state IN ('staged', 'published')", name=op.f("ck_chunks_state")),
        sa.CheckConstraint(
            "source_type IN ('code', 'doc', 'commit', 'issue', 'pr')",
            name=op.f("ck_chunks_source_type"),
        ),
        sa.CheckConstraint("chunk_index >= 0", name=op.f("ck_chunks_chunk_index_nonneg")),
        sa.CheckConstraint(
            "chunking_method IN ('ast', 'fallback', 'heading', 'record', 'naive')",
            name=op.f("ck_chunks_chunking_method"),
        ),
        sa.CheckConstraint("char_length(text) <= 50000", name=op.f("ck_chunks_text_max_length")),
        sa.CheckConstraint("token_count > 0", name=op.f("ck_chunks_token_count_positive")),
        sa.CheckConstraint(
            "(start_line IS NULL AND end_line IS NULL) OR "
            "(start_line IS NOT NULL AND end_line IS NOT NULL "
            "AND start_line >= 1 AND start_line <= end_line)",
            name=op.f("ck_chunks_line_range_valid"),
        ),
        sa.CheckConstraint(
            "commit_sha IS NULL OR commit_sha ~ '^[0-9a-f]{40}$'",
            name=op.f("ck_chunks_commit_sha_hex"),
        ),
        sa.CheckConstraint(
            "item_state IS NULL OR item_state IN ('open', 'closed', 'merged')",
            name=op.f("ck_chunks_item_state"),
        ),
        sa.CheckConstraint(
            "(state = 'staged') = (job_id IS NOT NULL)",
            name=op.f("ck_chunks_staged_requires_job_id"),
        ),
        sa.CheckConstraint(
            "state <> 'published' OR embedding IS NOT NULL",
            name=op.f("ck_chunks_published_requires_embedding"),
        ),
        sa.CheckConstraint(
            "source_type NOT IN ('code', 'doc') OR "
            "(file_path IS NOT NULL AND start_line IS NOT NULL AND end_line IS NOT NULL)",
            name=op.f("ck_chunks_code_doc_requires_file_lines"),
        ),
        sa.CheckConstraint(
            "source_type <> 'commit' OR commit_sha IS NOT NULL",
            name=op.f("ck_chunks_commit_requires_sha"),
        ),
        sa.CheckConstraint(
            "source_type NOT IN ('issue', 'pr') OR issue_number IS NOT NULL",
            name=op.f("ck_chunks_issue_pr_requires_number"),
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
            name=op.f("fk_chunks_job_id_jobs"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["repo_id"],
            ["repositories.id"],
            name=op.f("fk_chunks_repo_id_repositories"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chunks")),
    )
    op.create_index(
        "chunks_nk_file",
        "chunks",
        ["repo_id", "state", "file_path", "chunk_index"],
        unique=True,
        postgresql_where=sa.text("source_type IN ('code', 'doc')"),
    )
    op.create_index(
        "chunks_nk_commit",
        "chunks",
        ["repo_id", "state", "commit_sha", "chunk_index"],
        unique=True,
        postgresql_where=sa.text("source_type = 'commit'"),
    )
    op.create_index(
        "chunks_nk_issue",
        "chunks",
        ["repo_id", "state", "source_type", "issue_number", "chunk_index"],
        unique=True,
        postgresql_where=sa.text("source_type IN ('issue', 'pr')"),
    )
    op.create_index(
        "chunks_repo_filter",
        "chunks",
        ["repo_id", "state", "source_type"],
        unique=False,
    )
    op.create_index(
        "chunks_staged_job",
        "chunks",
        ["job_id"],
        unique=False,
        postgresql_where=sa.text("state = 'staged'"),
    )
    op.create_index(
        "chunks_hash",
        "chunks",
        ["repo_id", "content_hash"],
        unique=False,
        postgresql_where=sa.text("state = 'published'"),
    )
    op.create_index(
        "chunks_symbol",
        "chunks",
        ["repo_id", "qualified_symbol_name"],
        unique=False,
        postgresql_where=sa.text("state = 'published'"),
    )
    op.create_index(
        "chunks_fts",
        "chunks",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
        postgresql_where=sa.text("state = 'published'"),
    )
    op.create_index(
        "chunks_trgm_symbol",
        "chunks",
        ["qualified_symbol_name"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"qualified_symbol_name": "gin_trgm_ops"},
        postgresql_where=sa.text("state = 'published'"),
    )
    op.create_index(
        "chunks_trgm_path",
        "chunks",
        ["file_path"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"file_path": "gin_trgm_ops"},
        postgresql_where=sa.text("state = 'published'"),
    )


def downgrade() -> None:
    op.drop_table("chunks")
    op.drop_table("jobs")
    op.drop_table("repositories")
    op.drop_table("users")
