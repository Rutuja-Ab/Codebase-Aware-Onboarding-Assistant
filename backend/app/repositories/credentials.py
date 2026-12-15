"""Self-only repository queries for encrypted GitHub credentials (DATABASE §3.2, §7)."""

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models.github_credential import GitHubCredential


def get_credential_for_user(
    session: Session,
    *,
    user_id: uuid.UUID,
) -> GitHubCredential | None:
    """Fetch the encrypted GitHub credential owned by user_id, or None."""
    stmt = select(GitHubCredential).where(GitHubCredential.user_id == user_id)
    return session.scalar(stmt)


def upsert_encrypted_credential(
    session: Session,
    *,
    user_id: uuid.UUID,
    token_ciphertext: bytes,
    key_version: int,
) -> GitHubCredential:
    """Insert or update the encrypted OAuth token for user_id."""
    existing = get_credential_for_user(session, user_id=user_id)
    now = datetime.now(UTC)
    if existing is not None:
        existing.token_ciphertext = token_ciphertext
        existing.key_version = key_version
        existing.updated_at = now
        session.flush()
        return existing

    cred = GitHubCredential(
        user_id=user_id,
        token_ciphertext=token_ciphertext,
        key_version=key_version,
        updated_at=now,
    )
    session.add(cred)
    session.flush()
    return cred


def delete_credential_for_user(session: Session, *, user_id: uuid.UUID) -> bool:
    """Delete stored GitHub credential for user_id; return True if a row was removed."""
    result = session.execute(
        delete(GitHubCredential).where(GitHubCredential.user_id == user_id)
    )
    session.flush()
    # SQLAlchemy DML execute() returns CursorResult; cast preserves strict mypy typing.
    return bool(cast(CursorResult[Any], result).rowcount)
