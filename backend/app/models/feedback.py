"""ORM model for the feedback table (DATABASE §3.10)."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import FeedbackRating

_FEEDBACK_RATINGS_SQL = ", ".join(f"'{v.value}'" for v in FeedbackRating)


class Feedback(Base):
    """Single helpful/not_helpful rating per assistant message."""

    __tablename__ = "feedback"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=False,
    )
    rating: Mapped[str] = mapped_column(Text, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint(f"rating IN ({_FEEDBACK_RATINGS_SQL})", name="rating"),
        CheckConstraint(
            "comment IS NULL OR char_length(comment) <= 2000",
            name="comment_max_length",
        ),
        Index("feedback_message_uk", "message_id", unique=True),
    )
