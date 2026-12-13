"""ORM model for the jobs table (DATABASE §3.5)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import JobStage, JobStatus, JobType

_JOB_TYPES_SQL = ", ".join(f"'{v.value}'" for v in JobType)
_JOB_STATUSES_SQL = ", ".join(f"'{v.value}'" for v in JobStatus)
_JOB_STAGES_SQL = ", ".join(f"'{v.value}'" for v in JobStage)


class Job(Base):
    """Background indexing (or future guide) job with lease and retry state."""

    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    repo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    guide_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("onboarding_guides.id", ondelete="SET NULL"),
        nullable=True,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress_done: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    progress_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'::jsonb"),
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    locked_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(f"type IN ({_JOB_TYPES_SQL})", name="type"),
        CheckConstraint(f"status IN ({_JOB_STATUSES_SQL})", name="status"),
        CheckConstraint(f"stage IS NULL OR stage IN ({_JOB_STAGES_SQL})", name="stage"),
        CheckConstraint("progress_done >= 0", name="progress_done_nonneg"),
        CheckConstraint(
            "progress_total IS NULL OR progress_total >= 0",
            name="progress_total_nonneg",
        ),
        CheckConstraint(
            "target_sha IS NULL OR target_sha ~ '^[0-9a-f]{40}$'",
            name="target_sha_hex",
        ),
        CheckConstraint("attempt >= 0", name="attempt_nonneg"),
        CheckConstraint("max_attempts > 0", name="max_attempts_positive"),
        CheckConstraint("guide_id IS NULL OR type = 'guide'", name="guide_id_requires_guide_type"),
        Index(
            "jobs_one_active_per_repo",
            "repo_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index(
            "jobs_claim",
            "run_after",
            "created_at",
            postgresql_where=text("status = 'queued'"),
        ),
        Index(
            "jobs_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'running'"),
        ),
        Index("jobs_by_repo", "repo_id", desc("created_at")),
    )
