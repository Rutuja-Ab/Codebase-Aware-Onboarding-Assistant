"""ORM model for the chunks table (DATABASE §3.6)."""

import uuid
from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Text,
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import ARRAY, TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import DEFAULT_EMBEDDING_DIM
from app.db.base import Base
from app.models.enums import ChunkingMethod, ChunkState, ItemState, SourceType

_CHUNK_STATES_SQL = ", ".join(f"'{v.value}'" for v in ChunkState)
_SOURCE_TYPES_SQL = ", ".join(f"'{v.value}'" for v in SourceType)
_CHUNKING_METHODS_SQL = ", ".join(f"'{v.value}'" for v in ChunkingMethod)
_ITEM_STATES_SQL = ", ".join(f"'{v.value}'" for v in ItemState)

CHUNK_SEARCH_VECTOR_EXPR = (
    "to_tsvector('simple', coalesce(text, '') || ' ' || "
    "coalesce(qualified_symbol_name, '') || ' ' || coalesce(file_path, ''))"
)


class Chunk(Base):
    """Central retrieval unit stored with staged/published lifecycle and hybrid search columns."""

    __tablename__ = "chunks"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=sql_text("gen_random_uuid()"),
    )
    repo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        nullable=True,
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    chunking_method: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(DEFAULT_EMBEDDING_DIM),
        nullable=True,
    )
    search_vector: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(CHUNK_SEARCH_VECTOR_EXPR, persisted=True),
        nullable=True,
    )
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    symbol_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    qualified_symbol_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    symbol_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_symbol: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    issue_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    item_state: Mapped[str | None] = mapped_column(Text, nullable=True)
    labels: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(f"state IN ({_CHUNK_STATES_SQL})", name="state"),
        CheckConstraint(f"source_type IN ({_SOURCE_TYPES_SQL})", name="source_type"),
        CheckConstraint("chunk_index >= 0", name="chunk_index_nonneg"),
        CheckConstraint(
            f"chunking_method IN ({_CHUNKING_METHODS_SQL})",
            name="chunking_method",
        ),
        CheckConstraint("char_length(text) <= 50000", name="text_max_length"),
        CheckConstraint("token_count > 0", name="token_count_positive"),
        CheckConstraint(
            "(start_line IS NULL AND end_line IS NULL) OR "
            "(start_line IS NOT NULL AND end_line IS NOT NULL "
            "AND start_line >= 1 AND start_line <= end_line)",
            name="line_range_valid",
        ),
        CheckConstraint(
            "commit_sha IS NULL OR commit_sha ~ '^[0-9a-f]{40}$'",
            name="commit_sha_hex",
        ),
        CheckConstraint(
            f"item_state IS NULL OR item_state IN ({_ITEM_STATES_SQL})",
            name="item_state",
        ),
        CheckConstraint(
            "(state = 'staged') = (job_id IS NOT NULL)",
            name="staged_requires_job_id",
        ),
        CheckConstraint(
            "state <> 'published' OR embedding IS NOT NULL",
            name="published_requires_embedding",
        ),
        CheckConstraint(
            "source_type NOT IN ('code', 'doc') OR "
            "(file_path IS NOT NULL AND start_line IS NOT NULL AND end_line IS NOT NULL)",
            name="code_doc_requires_file_lines",
        ),
        CheckConstraint(
            "source_type <> 'commit' OR commit_sha IS NOT NULL",
            name="commit_requires_sha",
        ),
        CheckConstraint(
            "source_type NOT IN ('issue', 'pr') OR issue_number IS NOT NULL",
            name="issue_pr_requires_number",
        ),
        # Natural-key uniqueness (DATABASE §6.1)
        Index(
            "chunks_nk_file",
            "repo_id",
            "state",
            "file_path",
            "chunk_index",
            unique=True,
            postgresql_where=sql_text("source_type IN ('code', 'doc')"),
        ),
        Index(
            "chunks_nk_commit",
            "repo_id",
            "state",
            "commit_sha",
            "chunk_index",
            unique=True,
            postgresql_where=sql_text("source_type = 'commit'"),
        ),
        Index(
            "chunks_nk_issue",
            "repo_id",
            "state",
            "source_type",
            "issue_number",
            "chunk_index",
            unique=True,
            postgresql_where=sql_text("source_type IN ('issue', 'pr')"),
        ),
        # Query-support indexes (DATABASE §6.2)
        Index("chunks_repo_filter", "repo_id", "state", "source_type"),
        Index(
            "chunks_staged_job",
            "job_id",
            postgresql_where=sql_text("state = 'staged'"),
        ),
        Index(
            "chunks_hash",
            "repo_id",
            "content_hash",
            postgresql_where=sql_text("state = 'published'"),
        ),
        Index(
            "chunks_symbol",
            "repo_id",
            "qualified_symbol_name",
            postgresql_where=sql_text("state = 'published'"),
        ),
        Index(
            "chunks_fts",
            "search_vector",
            postgresql_using="gin",
            postgresql_where=sql_text("state = 'published'"),
        ),
        Index(
            "chunks_trgm_symbol",
            "qualified_symbol_name",
            postgresql_using="gin",
            postgresql_ops={"qualified_symbol_name": "gin_trgm_ops"},
            postgresql_where=sql_text("state = 'published'"),
        ),
        Index(
            "chunks_trgm_path",
            "file_path",
            postgresql_using="gin",
            postgresql_ops={"file_path": "gin_trgm_ops"},
            postgresql_where=sql_text("state = 'published'"),
        ),
    )
