"""Repository queries for the users table."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.user import User


def get_user_by_id(session: Session, *, user_id: uuid.UUID) -> User | None:
    """Fetch a user by internal UUID, or None if not found."""
    stmt = select(User).where(User.id == user_id)
    return session.scalar(stmt)


def get_user_by_github_id(session: Session, *, github_id: int) -> User | None:
    """Fetch a user by stable GitHub numeric ID, or None if not found."""
    stmt = select(User).where(User.github_id == github_id)
    return session.scalar(stmt)


def upsert_user(
    session: Session,
    *,
    github_id: int,
    username: str,
    avatar_url: str | None = None,
) -> User:
    """Create a user on first login or refresh username/avatar on subsequent logins."""
    existing = get_user_by_github_id(session, github_id=github_id)
    if existing is not None:
        existing.username = username
        existing.avatar_url = avatar_url
        session.flush()
        return existing

    user = User(github_id=github_id, username=username, avatar_url=avatar_url)
    session.add(user)
    session.flush()
    return user
