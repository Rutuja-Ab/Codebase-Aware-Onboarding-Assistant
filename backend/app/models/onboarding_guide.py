"""ORM model for the onboarding_guides table (DATABASE §3.11)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import GuideStatus

_GUIDE_STATUSES_SQL = ", ".join(f"'{v.value}'" for v in GuideStatus)


class OnboardingGuide(Base):
    """Versioned onboarding guide generated for a repository at an indexed commit SHA."""

    __tablename__ = "onboarding_guides"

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
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    indexed_sha: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    content_md: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("indexed_sha ~ '^[0-9a-f]{40}$'", name="indexed_sha_hex"),
        CheckConstraint(f"status IN ({_GUIDE_STATUSES_SQL})", name="status"),
        Index("guides_repo_version_uk", "repo_id", "version", unique=True),
    )
