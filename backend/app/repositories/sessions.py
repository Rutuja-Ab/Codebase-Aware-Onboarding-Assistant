"""Hash-indexed repository queries for the sessions table (DATABASE §3.3, §7)."""

import uuid
from datetime import datetime
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models.session import Session as SessionModel


def create_session_row(
    session: Session,
    *,
    token_hash: bytes,
    user_id: uuid.UUID | None,
    created_at: datetime,
    expires_at: datetime,
) -> SessionModel:
    """Insert a new server-side session keyed by token_hash."""
    row = SessionModel(
        token_hash=token_hash,
        user_id=user_id,
        created_at=created_at,
        last_seen_at=created_at,
        expires_at=expires_at,
    )
    session.add(row)
    session.flush()
    return row


def get_session_by_token_hash(
    session: Session,
    *,
    token_hash: bytes,
) -> SessionModel | None:
    """Look up a session strictly by its SHA-256 token_hash."""
    stmt = select(SessionModel).where(SessionModel.token_hash == token_hash)
    return session.scalar(stmt)


def touch_session(
    session: Session,
    *,
    session_row: SessionModel,
    last_seen_at: datetime,
) -> SessionModel:
    """Update last_seen_at on active request activity."""
    session_row.last_seen_at = last_seen_at
    session.flush()
    return session_row


def delete_session_by_token_hash(session: Session, *, token_hash: bytes) -> bool:
    """Delete a session row by its token_hash; return True if deleted."""
    result = session.execute(
        delete(SessionModel).where(SessionModel.token_hash == token_hash)
    )
    session.flush()
    # SQLAlchemy DML execute() returns CursorResult; cast preserves strict mypy typing.
    return bool(cast(CursorResult[Any], result).rowcount)


def purge_expired_sessions(session: Session, *, now: datetime) -> int:
    """Delete all sessions whose expires_at <= now; return count deleted."""
    result = session.execute(
        delete(SessionModel).where(SessionModel.expires_at <= now)
    )
    session.flush()
    return int(cast(CursorResult[Any], result).rowcount or 0)
