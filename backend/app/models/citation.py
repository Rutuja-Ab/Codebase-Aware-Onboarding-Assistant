"""ORM model for the citations table (DATABASE §3.9)."""

import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import SourceType

_SOURCE_TYPES_SQL = ", ".join(f"'{v.value}'" for v in SourceType)


class Citation(Base):
    """Frozen grounded citation snapshot attached to a message or an onboarding guide."""

    __tablename__ = "citations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=True,
    )
    guide_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("onboarding_guides.id", ondelete="CASCADE"),
        nullable=True,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    issue_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "(message_id IS NOT NULL AND guide_id IS NULL) OR "
            "(message_id IS NULL AND guide_id IS NOT NULL)",
            name="parent_xor",
        ),
        CheckConstraint("ordinal >= 1", name="ordinal_positive"),
        CheckConstraint(f"source_type IN ({_SOURCE_TYPES_SQL})", name="source_type"),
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
        CheckConstraint("char_length(snippet) <= 50000", name="snippet_max_length"),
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
        Index(
            "citations_msg_ordinal_uk",
            "message_id",
            "ordinal",
            unique=True,
            postgresql_where=text("message_id IS NOT NULL"),
        ),
        Index(
            "citations_guide_ordinal_uk",
            "guide_id",
            "ordinal",
            unique=True,
            postgresql_where=text("guide_id IS NOT NULL"),
        ),
        Index(
            "citations_by_message",
            "message_id",
            postgresql_where=text("message_id IS NOT NULL"),
        ),
        Index(
            "citations_by_guide",
            "guide_id",
            postgresql_where=text("guide_id IS NOT NULL"),
        ),
    )
