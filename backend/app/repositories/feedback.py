"""Database helpers for message feedback upserts and lookups (DATABASE §3.10)."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.feedback import Feedback


def upsert_feedback(
    session: Session,
    *,
    message_id: uuid.UUID,
    rating: str,
    comment: str | None,
) -> Feedback:
    """Create or replace the single rating row for message_id (idempotent upsert)."""
    stmt = (
        pg_insert(Feedback)
        .values(
            message_id=message_id,
            rating=rating,
            comment=comment,
        )
        .on_conflict_do_update(
            index_elements=["message_id"],
            set_={
                "rating": rating,
                "comment": comment,
                "created_at": func.now(),
            },
        )
        .returning(Feedback)
    )
    row = session.scalars(stmt).one()
    session.flush()
    return row


def list_feedback_for_messages(
    session: Session,
    *,
    message_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, str]:
    """Return caller feedback rating keyed by message_id."""
    if not message_ids:
        return {}

    stmt = select(Feedback.message_id, Feedback.rating).where(
        Feedback.message_id.in_(list(message_ids))
    )
    return {msg_id: rating for msg_id, rating in session.execute(stmt).all()}
