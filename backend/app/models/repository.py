"""ORM model for the repositories table (DATABASE §3.4)."""

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import ChunkingStrategy, RepoStatus

_CHUNKING_STRATEGIES_SQL = ", ".join(f"'{v.value}'" for v in ChunkingStrategy)
_REPO_STATUSES_SQL = ", ".join(f"'{v.value}'" for v in RepoStatus)


class Repository(Base):
    """Indexed GitHub repository (user-owned, sample, or system eval baseline)."""

    __tablename__ = "repositories"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    is_sample: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    chunking_strategy: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'ast'")
    )
    github_owner: Mapped[str] = mapped_column(Text, nullable=False)
    github_name: Mapped[str] = mapped_column(Text, nullable=False)
    default_branch: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    indexed_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding_dim: Mapped[int | None] = mapped_column(Integer, nullable=True)
    files_indexed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    chunks_published: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    commits_indexed: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    issues_indexed: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_indexed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(
            f"chunking_strategy IN ({_CHUNKING_STRATEGIES_SQL})",
            name="chunking_strategy",
        ),
        CheckConstraint(f"status IN ({_REPO_STATUSES_SQL})", name="status"),
        CheckConstraint(
            "indexed_sha IS NULL OR indexed_sha ~ '^[0-9a-f]{40}$'",
            name="indexed_sha_hex",
        ),
        CheckConstraint(
            "embedding_dim IS NULL OR embedding_dim > 0",
            name="embedding_dim_positive",
        ),
        CheckConstraint("files_indexed >= 0", name="files_indexed_nonneg"),
        CheckConstraint("chunks_published >= 0", name="chunks_published_nonneg"),
        CheckConstraint("commits_indexed >= 0", name="commits_indexed_nonneg"),
        CheckConstraint("issues_indexed >= 0", name="issues_indexed_nonneg"),
        CheckConstraint(
            "NOT is_sample OR owner_user_id IS NULL",
            name="sample_has_null_owner",
        ),
        CheckConstraint(
            "chunking_strategy <> 'naive' OR (owner_user_id IS NULL AND NOT is_sample)",
            name="naive_is_system_non_sample",
        ),
        CheckConstraint(
            "status <> 'ready' OR ("
            "indexed_sha IS NOT NULL AND embedding_model IS NOT NULL AND embedding_dim IS NOT NULL"
            ")",
            name="ready_requires_index_metadata",
        ),
        Index(
            "repos_owner_name_uk",
            "owner_user_id",
            func.lower(github_owner),
            func.lower(github_name),
            "chunking_strategy",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "repos_one_sample",
            "is_sample",
            unique=True,
            postgresql_where=text("is_sample = true"),
        ),
        Index("repos_owner_list", "owner_user_id", desc("created_at")),
    )
