"""Identity-aware queries for the conversations table (DATABASE §3.7, §7)."""

import uuid
from datetime import datetime

from sqlalchemy import and_, desc, or_, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation
from app.models.enums import MessageRole
from app.models.message import Message
from app.models.repository import Repository


def create_conversation(
    session: Session,
    *,
    repo_id: uuid.UUID,
    user_id: uuid.UUID | None,
    session_id: uuid.UUID | None,
) -> Conversation:
    """Create a conversation owned by either user_id or session_id (mutually exclusive)."""
    conversation = Conversation(
        repo_id=repo_id,
        user_id=user_id,
        session_id=None if user_id is not None else session_id,
    )
    session.add(conversation)
    session.flush()
    return conversation


def get_conversation_for_caller(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    caller_user_id: uuid.UUID | None,
    caller_session_id: uuid.UUID | None,
) -> Conversation | None:
    """Fetch a conversation only if owned by the caller and its parent repo is readable."""
    if caller_user_id is not None:
        stmt = (
            select(Conversation)
            .join(Repository, Conversation.repo_id == Repository.id)
            .where(
                Conversation.id == conversation_id,
                Conversation.user_id == caller_user_id,
                or_(
                    Repository.owner_user_id == caller_user_id,
                    Repository.is_sample.is_(True),
                ),
            )
        )
        return session.scalar(stmt)

    if caller_session_id is not None:
        stmt = (
            select(Conversation)
            .join(Repository, Conversation.repo_id == Repository.id)
            .where(
                Conversation.id == conversation_id,
                Conversation.session_id == caller_session_id,
                Repository.is_sample.is_(True),
            )
        )
        return session.scalar(stmt)

    return None


def list_conversations_for_caller(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller_user_id: uuid.UUID | None,
    caller_session_id: uuid.UUID | None,
    limit: int = 20,
    cursor_created_at: datetime | None = None,
    cursor_id: uuid.UUID | None = None,
) -> list[Conversation]:
    """List the caller's own conversations for repo_id, newest first."""
    if caller_user_id is not None:
        owner_predicate = Conversation.user_id == caller_user_id
    elif caller_session_id is not None:
        owner_predicate = Conversation.session_id == caller_session_id
    else:
        return []

    predicates = [
        Conversation.repo_id == repo_id,
        owner_predicate,
    ]
    if cursor_created_at is not None and cursor_id is not None:
        predicates.append(
            or_(
                Conversation.created_at < cursor_created_at,
                and_(
                    Conversation.created_at == cursor_created_at,
                    Conversation.id < cursor_id,
                ),
            )
        )

    stmt = (
        select(Conversation)
        .where(*predicates)
        .order_by(desc(Conversation.created_at), desc(Conversation.id))
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def get_first_user_messages_for_conversations(
    session: Session,
    *,
    conversation_ids: list[uuid.UUID],
) -> dict[uuid.UUID, str]:
    """Return the first user message content keyed by conversation_id."""
    if not conversation_ids:
        return {}

    stmt = (
        select(Message.conversation_id, Message.content)
        .where(
            Message.conversation_id.in_(conversation_ids),
            Message.role == MessageRole.USER.value,
        )
        .order_by(Message.conversation_id, Message.created_at.asc(), Message.id.asc())
    )
    previews: dict[uuid.UUID, str] = {}
    for conv_id, content in session.execute(stmt).all():
        if conv_id not in previews:
            previews[conv_id] = content
    return previews
