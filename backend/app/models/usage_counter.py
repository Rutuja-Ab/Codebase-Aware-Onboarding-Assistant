"""ORM model for the usage_counters table (DATABASE §3.12)."""

from datetime import date

from sqlalchemy import CheckConstraint, Date, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import UsageLimitType, UsageSubjectType

_SUBJECT_TYPES_SQL = ", ".join(f"'{v.value}'" for v in UsageSubjectType)
_LIMIT_TYPES_SQL = ", ".join(f"'{v.value}'" for v in UsageLimitType)


class UsageCounter(Base):
    """Daily business quota counter keyed by (subject_type, subject_id, limit_type, day)."""

    __tablename__ = "usage_counters"

    subject_type: Mapped[str] = mapped_column(Text, primary_key=True)
    subject_id: Mapped[str] = mapped_column(Text, primary_key=True)
    limit_type: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )

    __table_args__ = (
        CheckConstraint(f"subject_type IN ({_SUBJECT_TYPES_SQL})", name="subject_type"),
        CheckConstraint(f"limit_type IN ({_LIMIT_TYPES_SQL})", name="limit_type"),
        CheckConstraint("count >= 0", name="count_nonneg"),
    )
