"""Session lifecycle and encrypted credential service (FR-1.1-1.3, API §3.1)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.security import (
    TokenEncryptor,
    generate_session_token,
    hash_session_token,
)
from app.repositories.credentials import (
    get_credential_for_user,
    upsert_encrypted_credential,
)
from app.repositories.sessions import (
    create_session_row,
    delete_session_by_token_hash,
    get_session_by_token_hash,
    touch_session,
)


@dataclass(frozen=True, slots=True)
class ActiveSession:
    """Validated in-memory representation of the caller's session."""

    session_id: uuid.UUID
    user_id: uuid.UUID | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime

    @property
    def is_authenticated(self) -> bool:
        """True when backed by a signed-in user rather than an anonymous visitor."""
        return self.user_id is not None


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now if now.tzinfo is not None else now.replace(tzinfo=UTC)


def create_signed_in_session(
    session: Session,
    *,
    user_id: uuid.UUID,
    lifetime_hours: int = 168,
    now: datetime | None = None,
) -> tuple[str, ActiveSession]:
    """Always issue a brand-new session token on login (prevents session fixation)."""
    current = _utc_now(now)
    raw_token = generate_session_token()
    row = create_session_row(
        session,
        token_hash=hash_session_token(raw_token),
        user_id=user_id,
        created_at=current,
        expires_at=current + timedelta(hours=lifetime_hours),
    )
    return raw_token, ActiveSession(
        session_id=row.id,
        user_id=row.user_id,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
    )


def create_anonymous_session(
    session: Session,
    *,
    lifetime_hours: int = 24,
    now: datetime | None = None,
) -> tuple[str, ActiveSession]:
    """Issue a time-bounded anonymous session (user_id IS NULL) for sample-repo Q&A."""
    current = _utc_now(now)
    raw_token = generate_session_token()
    row = create_session_row(
        session,
        token_hash=hash_session_token(raw_token),
        user_id=None,
        created_at=current,
        expires_at=current + timedelta(hours=lifetime_hours),
    )
    return raw_token, ActiveSession(
        session_id=row.id,
        user_id=None,
        created_at=row.created_at,
        last_seen_at=row.last_seen_at,
        expires_at=row.expires_at,
    )


def resolve_session(
    session: Session,
    *,
    raw_token: str | None,
    idle_hours: int = 24,
    now: datetime | None = None,
) -> ActiveSession | None:
    """Resolve raw cookie token; enforce absolute expiry and signed-in idle timeout."""
    if not raw_token or not raw_token.strip():
        return None

    token_hash = hash_session_token(raw_token)
    row = get_session_by_token_hash(session, token_hash=token_hash)
    if row is None:
        return None

    current = _utc_now(now)
    expires_at = _utc_now(row.expires_at)
    last_seen_at = _utc_now(row.last_seen_at)

    is_expired = current >= expires_at
    is_idle_expired = row.user_id is not None and (
        current - last_seen_at >= timedelta(hours=idle_hours)
    )
    if is_expired or is_idle_expired:
        delete_session_by_token_hash(session, token_hash=token_hash)
        return None

    updated = touch_session(session, session_row=row, last_seen_at=current)
    return ActiveSession(
        session_id=updated.id,
        user_id=updated.user_id,
        created_at=_utc_now(updated.created_at),
        last_seen_at=_utc_now(updated.last_seen_at),
        expires_at=_utc_now(updated.expires_at),
    )


def revoke_session(session: Session, *, raw_token: str | None) -> bool:
    """Idempotently revoke a session by raw cookie token."""
    if not raw_token or not raw_token.strip():
        return False
    return delete_session_by_token_hash(session, token_hash=hash_session_token(raw_token))


def store_github_token(
    session: Session,
    *,
    user_id: uuid.UUID,
    access_token: str,
    encryptor: TokenEncryptor,
) -> None:
    """Encrypt and store a user's GitHub OAuth token at rest."""
    ciphertext, version = encryptor.encrypt(access_token)
    upsert_encrypted_credential(
        session,
        user_id=user_id,
        token_ciphertext=ciphertext,
        key_version=version,
    )


def load_github_token(
    session: Session,
    *,
    user_id: uuid.UUID,
    encryptor: TokenEncryptor,
) -> str | None:
    """Decrypt a user's GitHub OAuth token in memory for server-side GitHub calls."""
    cred = get_credential_for_user(session, user_id=user_id)
    if cred is None:
        return None
    return encryptor.decrypt(cred.token_ciphertext, key_version=cred.key_version)
