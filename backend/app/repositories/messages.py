"""Identity-aware queries for the messages table (DATABASE §3.8, §7)."""

import uuid
from typing import Any

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.enums import MessageStatus
from app.models.message import Message
from app.models.repository import Repository


def create_message(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    role: str,
    content: str,
    message_id: uuid.UUID | None = None,
    status: str = MessageStatus.COMPLETE.value,
    partially_unsupported: bool = False,
    model: str | None = None,
    prompt_version: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    first_token_ms: int | None = None,
    latency_ms: int | None = None,
    # Heterogeneous diagnostic JSONB payload per retrieval channel.
    retrieval_trace: dict[str, Any] | list[Any] | None = None,
) -> Message:
    """Persist a user or assistant turn inside a conversation."""
    row = Message(
        id=message_id if message_id is not None else uuid.uuid4(),
        conversation_id=conversation_id,
        role=role,
        content=content,
        status=status,
        partially_unsupported=partially_unsupported,
        model=model,
        prompt_version=prompt_version,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        first_token_ms=first_token_ms,
        latency_ms=latency_ms,
        retrieval_trace=retrieval_trace,
    )
    session.add(row)
    session.flush()
    return row


def list_messages_for_conversation(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    limit: int = 200,
) -> list[Message]:
    """Return conversation messages oldest first, capped at limit (API §7.5)."""
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.created_at.asc(), Message.id.asc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def get_recent_messages_for_context(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    limit: int = 10,
) -> list[Message]:
    """Return up to the last N messages of a conversation in chronological order."""
    if limit <= 0:
        return []
    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(desc(Message.created_at), desc(Message.id))
        .limit(limit)
    )
    rows = list(session.scalars(stmt).all())
    rows.reverse()
    return rows


def get_message_for_caller(
    session: Session,
    *,
    message_id: uuid.UUID,
    caller_user_id: uuid.UUID | None,
    caller_session_id: uuid.UUID | None,
) -> tuple[Message, Conversation, Repository] | None:
    """Authorize a message through its parent conversation and repository."""
    if caller_user_id is not None:
        stmt = (
            select(Message, Conversation, Repository)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .join(Repository, Conversation.repo_id == Repository.id)
            .where(
                Message.id == message_id,
                Conversation.user_id == caller_user_id,
                or_(
                    Repository.owner_user_id == caller_user_id,
                    Repository.is_sample.is_(True),
                ),
            )
        )
        row = session.execute(stmt).first()
        return (row[0], row[1], row[2]) if row is not None else None

    if caller_session_id is not None:
        stmt = (
            select(Message, Conversation, Repository)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .join(Repository, Conversation.repo_id == Repository.id)
            .where(
                Message.id == message_id,
                Conversation.session_id == caller_session_id,
                Repository.is_sample.is_(True),
            )
        )
        row = session.execute(stmt).first()
        return (row[0], row[1], row[2]) if row is not None else None

    return None
