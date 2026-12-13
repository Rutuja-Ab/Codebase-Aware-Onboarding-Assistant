"""ORM model for the messages table (DATABASE §3.8)."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import MessageRole, MessageStatus

_MESSAGE_ROLES_SQL = ", ".join(f"'{v.value}'" for v in MessageRole)
_MESSAGE_STATUSES_SQL = ", ".join(f"'{v.value}'" for v in MessageStatus)


class Message(Base):
    """User or assistant turn within a conversation."""

    __tablename__ = "messages"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text(f"'{MessageStatus.COMPLETE.value}'"),
    )
    partially_unsupported: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_token_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Diagnostic retrieval metadata is heterogeneous JSON per retrieval channel.
    retrieval_trace: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        # clock_timestamp() ensures back-to-back inserts inside one transaction keep strict order.
        server_default=text("clock_timestamp()"),
    )

    __table_args__ = (
        CheckConstraint(f"role IN ({_MESSAGE_ROLES_SQL})", name="role"),
        CheckConstraint("char_length(content) <= 50000", name="content_max_length"),
        CheckConstraint(f"status IN ({_MESSAGE_STATUSES_SQL})", name="status"),
        CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0",
            name="input_tokens_nonneg",
        ),
        CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name="output_tokens_nonneg",
        ),
        CheckConstraint(
            "first_token_ms IS NULL OR first_token_ms >= 0",
            name="first_token_ms_nonneg",
        ),
        CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0",
            name="latency_ms_nonneg",
        ),
        Index("messages_by_conv", "conversation_id", "created_at"),
    )
