"""Atomic PostgreSQL repository queries for daily usage_counters (DATABASE §3.12, §9.4)."""

from datetime import date
from typing import Any, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models.enums import UsageLimitType, UsageSubjectType
from app.models.usage_counter import UsageCounter


def reserve_usage_counter(
    session: Session,
    *,
    subject_type: UsageSubjectType,
    subject_id: str,
    limit_type: UsageLimitType,
    day: date,
    limit: int,
) -> int | None:
    """Atomically increment daily usage if below limit; return new count or None if full."""
    if limit <= 0:
        return None

    stmt = (
        pg_insert(UsageCounter)
        .values(
            subject_type=subject_type.value,
            subject_id=subject_id,
            limit_type=limit_type.value,
            day=day,
            count=1,
        )
        .on_conflict_do_update(
            index_elements=["subject_type", "subject_id", "limit_type", "day"],
            set_={"count": UsageCounter.count + 1},
            where=UsageCounter.count < limit,
        )
        .returning(UsageCounter.count)
    )
    return session.execute(stmt).scalar_one_or_none()


def refund_usage_counter(
    session: Session,
    *,
    subject_type: UsageSubjectType,
    subject_id: str,
    limit_type: UsageLimitType,
    day: date,
) -> int:
    """Atomically decrement daily usage floored at zero (never negative)."""
    stmt = (
        update(UsageCounter)
        .where(
            UsageCounter.subject_type == subject_type.value,
            UsageCounter.subject_id == subject_id,
            UsageCounter.limit_type == limit_type.value,
            UsageCounter.day == day,
        )
        .values(count=func.greatest(UsageCounter.count - 1, 0))
        .returning(UsageCounter.count)
    )
    updated = session.execute(stmt).scalar_one_or_none()
    return int(updated) if updated is not None else 0


def get_usage_counts_for_day(
    session: Session,
    *,
    subject_type: UsageSubjectType,
    subject_id: str,
    day: date,
) -> dict[str, int]:
    """Return {limit_type: count} for one subject on UTC day."""
    stmt = select(UsageCounter.limit_type, UsageCounter.count).where(
        UsageCounter.subject_type == subject_type.value,
        UsageCounter.subject_id == subject_id,
        UsageCounter.day == day,
    )
    return {limit_type: int(count) for limit_type, count in session.execute(stmt).all()}


def purge_old_usage_counters(session: Session, *, before_day: date) -> int:
    """Delete usage_counters strictly older than before_day (DATABASE §10 retention)."""
    result = session.execute(delete(UsageCounter).where(UsageCounter.day < before_day))
    session.flush()
    # SQLAlchemy DML execute() returns CursorResult; cast preserves strict mypy typing.
    return int(cast(CursorResult[Any], result).rowcount or 0)
