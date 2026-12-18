"""Business quota reservation, refunds, repo-count checks, and cooldown rules (API §9.1)."""

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ErrorCode, RateLimitExceededError
from app.models.enums import UsageLimitType, UsageSubjectType
from app.repositories.jobs import get_latest_index_job_created_at
from app.repositories.repositories import count_repositories_for_owner
from app.repositories.usage import (
    get_usage_counts_for_day,
    refund_usage_counter,
    reserve_usage_counter,
)

GLOBAL_USAGE_SUBJECT_ID = "global"


@dataclass(frozen=True, slots=True)
class QuotaBucketStatus:
    """Limit, used count, and remaining allowance for one daily quota."""

    limit: int
    used: int
    remaining: int


@dataclass(frozen=True, slots=True)
class RepoQuotaStatus:
    """Repository count allowance for a signed-in user."""

    limit: int
    used: int


@dataclass(frozen=True, slots=True)
class UsageSummary:
    """Caller-scoped quota summary returned by GET /api/v1/usage."""

    day: str
    resets_at: str
    question: QuotaBucketStatus
    guide: QuotaBucketStatus | None
    repos: RepoQuotaStatus | None


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    return now if now.tzinfo is not None else now.replace(tzinfo=UTC)


def utc_day_bounds(now: datetime | None = None) -> tuple[date, datetime, int]:
    """Return (utc_day, next_midnight_utc, seconds_until_reset)."""
    current = _utc_now(now)
    utc_day = current.date()
    next_midnight = datetime.combine(utc_day + timedelta(days=1), time.min, tzinfo=UTC)
    retry_after = max(1, math.ceil((next_midnight - current).total_seconds()))
    return utc_day, next_midnight, retry_after


def format_utc_iso(dt: datetime) -> str:
    """Format a UTC datetime with trailing Z."""
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def reserve_daily_quota(
    session: Session,
    *,
    subject_type: UsageSubjectType,
    subject_id: str,
    limit_type: UsageLimitType,
    limit: int,
    now: datetime | None = None,
) -> int:
    """Atomically reserve one daily quota unit or raise 429 quota_exceeded."""
    utc_day, next_midnight, retry_after = utc_day_bounds(now)
    resets_at_iso = format_utc_iso(next_midnight)
    new_count = reserve_usage_counter(
        session,
        subject_type=subject_type,
        subject_id=subject_id,
        limit_type=limit_type,
        day=utc_day,
        limit=limit,
    )
    if new_count is None:
        raise RateLimitExceededError(
            code=ErrorCode.QUOTA_EXCEEDED,
            message=f"Daily {limit_type.value} limit ({limit}) reached; resets at {resets_at_iso}.",
            retry_after=retry_after,
            details={"limit": limit_type.value, "resets_at": resets_at_iso},
        )
    return new_count


def refund_daily_quota(
    session: Session,
    *,
    subject_type: UsageSubjectType,
    subject_id: str,
    limit_type: UsageLimitType,
    now: datetime | None = None,
) -> int:
    """Refund one reserved quota unit when execution fails before output."""
    utc_day, _next_midnight, _retry_after = utc_day_bounds(now)
    return refund_usage_counter(
        session,
        subject_type=subject_type,
        subject_id=subject_id,
        limit_type=limit_type,
        day=utc_day,
    )


def reserve_global_question_quota(
    session: Session,
    *,
    limit: int | None,
    now: datetime | None = None,
) -> bool:
    """Reserve one unit from the demo-wide daily question cap if configured (> 0)."""
    if limit is None or limit <= 0:
        return False
    utc_day, next_midnight, retry_after = utc_day_bounds(now)
    resets_at_iso = format_utc_iso(next_midnight)
    new_count = reserve_usage_counter(
        session,
        subject_type=UsageSubjectType.GLOBAL,
        subject_id=GLOBAL_USAGE_SUBJECT_ID,
        limit_type=UsageLimitType.QUESTION,
        day=utc_day,
        limit=limit,
    )
    if new_count is None:
        raise RateLimitExceededError(
            code=ErrorCode.QUOTA_EXCEEDED,
            message=(
                f"Live demo daily limit ({limit}) reached; resets at {resets_at_iso}. "
                "Watch the walkthrough video in the repository README or check back after reset."
            ),
            retry_after=retry_after,
            details={"limit": "global_question", "resets_at": resets_at_iso},
        )
    return True


def refund_global_question_quota(
    session: Session,
    *,
    now: datetime | None = None,
) -> int:
    """Refund one reserved unit of the demo-wide daily question counter."""
    return refund_daily_quota(
        session,
        subject_type=UsageSubjectType.GLOBAL,
        subject_id=GLOBAL_USAGE_SUBJECT_ID,
        limit_type=UsageLimitType.QUESTION,
        now=now,
    )


def check_repo_limit(
    session: Session,
    *,
    owner_user_id: uuid.UUID,
    max_repos: int,
) -> None:
    """Enforce per-user repository count cap (409 repo_limit_reached, API-10)."""
    used = count_repositories_for_owner(session, owner_user_id=owner_user_id)
    if used >= max_repos:
        raise ConflictError(
            code=ErrorCode.REPO_LIMIT_REACHED,
            message=f"Repository limit ({max_repos}) reached; delete an existing repo first.",
            details={"limit": max_repos},
        )


def check_reindex_cooldown(
    session: Session,
    *,
    repo_id: uuid.UUID,
    cooldown_minutes: int,
    now: datetime | None = None,
) -> None:
    """Enforce per-repo re-index cooldown based on latest index job creation time."""
    if cooldown_minutes <= 0:
        return
    latest_created_at = get_latest_index_job_created_at(session, repo_id=repo_id)
    if latest_created_at is None:
        return

    current = _utc_now(now)
    latest_utc = _utc_now(latest_created_at)
    cooldown_window = timedelta(minutes=cooldown_minutes)
    elapsed = current - latest_utc
    if elapsed < cooldown_window:
        remaining = max(1, math.ceil((cooldown_window - elapsed).total_seconds()))
        raise RateLimitExceededError(
            code=ErrorCode.REINDEX_COOLDOWN,
            message="Repository was recently indexed; wait before re-indexing.",
            retry_after=remaining,
        )


def get_usage_summary(
    session: Session,
    *,
    user_id: uuid.UUID | None,
    client_ip_hash: str,
    max_questions_per_day: int,
    max_guides_per_day: int,
    max_anon_questions_per_ip_per_day: int,
    max_repos_per_user: int,
    now: datetime | None = None,
) -> UsageSummary:
    """Return signed-in user quotas or anonymous IP-keyed question quota (API §7.8)."""
    utc_day, next_midnight, _retry_after = utc_day_bounds(now)
    day_iso = utc_day.isoformat()
    resets_at_iso = format_utc_iso(next_midnight)

    if user_id is not None:
        counts = get_usage_counts_for_day(
            session,
            subject_type=UsageSubjectType.USER,
            subject_id=str(user_id),
            day=utc_day,
        )
        q_used = counts.get(UsageLimitType.QUESTION.value, 0)
        g_used = counts.get(UsageLimitType.GUIDE.value, 0)
        repos_used = count_repositories_for_owner(session, owner_user_id=user_id)
        return UsageSummary(
            day=day_iso,
            resets_at=resets_at_iso,
            question=QuotaBucketStatus(
                limit=max_questions_per_day,
                used=q_used,
                remaining=max(0, max_questions_per_day - q_used),
            ),
            guide=QuotaBucketStatus(
                limit=max_guides_per_day,
                used=g_used,
                remaining=max(0, max_guides_per_day - g_used),
            ),
            repos=RepoQuotaStatus(limit=max_repos_per_user, used=repos_used),
        )

    anon_counts = get_usage_counts_for_day(
        session,
        subject_type=UsageSubjectType.IP,
        subject_id=client_ip_hash,
        day=utc_day,
    )
    anon_used = anon_counts.get(UsageLimitType.QUESTION.value, 0)
    return UsageSummary(
        day=day_iso,
        resets_at=resets_at_iso,
        question=QuotaBucketStatus(
            limit=max_anon_questions_per_ip_per_day,
            used=anon_used,
            remaining=max(0, max_anon_questions_per_ip_per_day - anon_used),
        ),
        guide=None,
        repos=None,
    )
