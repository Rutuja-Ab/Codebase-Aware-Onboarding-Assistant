"""Integration tests for atomic quota reservation, refunds, UTC rollover, and cooldowns."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ErrorCode, RateLimitExceededError
from app.db.session import create_db_engine, create_session_factory
from app.models.enums import JobType, UsageLimitType, UsageSubjectType
from app.models.usage_counter import UsageCounter
from app.models.user import User
from app.repositories.jobs import create_job
from app.repositories.repositories import create_repository, delete_repository_for_owner
from app.repositories.usage import get_usage_counts_for_day
from app.services.usage.service import (
    check_reindex_cooldown,
    check_repo_limit,
    refund_daily_quota,
    reserve_daily_quota,
)
from tests.integration.conftest import _resolve_test_database_url


def test_concurrent_quota_reservations_cannot_exceed_limit() -> None:
    db_url = _resolve_test_database_url()
    assert db_url is not None
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    subject_id = f"concurrent-{uuid4()}"
    fixed_now = datetime(2026, 12, 12, 15, 0, tzinfo=UTC)

    def attempt_reserve() -> bool:
        with session_factory() as sess:
            try:
                reserve_daily_quota(
                    sess,
                    subject_type=UsageSubjectType.USER,
                    subject_id=subject_id,
                    limit_type=UsageLimitType.QUESTION,
                    limit=3,
                    now=fixed_now,
                )
                sess.commit()
                return True
            except RateLimitExceededError as exc:
                sess.rollback()
                assert exc.code == ErrorCode.QUOTA_EXCEEDED
                assert exc.retry_after is not None and exc.retry_after > 0
                assert exc.details is not None and exc.details["limit"] == "question"
                return False

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _i: attempt_reserve(), range(8)))

        assert outcomes.count(True) == 3
        assert outcomes.count(False) == 5

        with session_factory() as check_sess:
            counts = get_usage_counts_for_day(
                check_sess,
                subject_type=UsageSubjectType.USER,
                subject_id=subject_id,
                day=fixed_now.date(),
            )
            assert counts[UsageLimitType.QUESTION.value] == 3
    finally:
        with session_factory() as cleanup:
            cleanup.execute(delete(UsageCounter).where(UsageCounter.subject_id == subject_id))
            cleanup.commit()
        engine.dispose()


def test_refund_floored_at_zero_and_utc_day_rollover(db_session: Session) -> None:
    subject_id = f"rollover-{uuid4()}"
    day1 = datetime(2026, 12, 12, 23, 55, tzinfo=UTC)
    day2 = datetime(2026, 12, 13, 0, 5, tzinfo=UTC)

    assert (
        reserve_daily_quota(
            db_session,
            subject_type=UsageSubjectType.IP,
            subject_id=subject_id,
            limit_type=UsageLimitType.QUESTION,
            limit=1,
            now=day1,
        )
        == 1
    )

    with pytest.raises(RateLimitExceededError) as exc_info:
        reserve_daily_quota(
            db_session,
            subject_type=UsageSubjectType.IP,
            subject_id=subject_id,
            limit_type=UsageLimitType.QUESTION,
            limit=1,
            now=day1,
        )
    assert exc_info.value.details == {"limit": "question", "resets_at": "2026-12-13T00:00:00Z"}
    assert exc_info.value.retry_after == 300

    # Refund decrements to 0; an extra refund remains floored at 0.
    assert (
        refund_daily_quota(
            db_session,
            subject_type=UsageSubjectType.IP,
            subject_id=subject_id,
            limit_type=UsageLimitType.QUESTION,
            now=day1,
        )
        == 0
    )
    assert (
        refund_daily_quota(
            db_session,
            subject_type=UsageSubjectType.IP,
            subject_id=subject_id,
            limit_type=UsageLimitType.QUESTION,
            now=day1,
        )
        == 0
    )

    # Next UTC day starts fresh with count=1.
    assert (
        reserve_daily_quota(
            db_session,
            subject_type=UsageSubjectType.IP,
            subject_id=subject_id,
            limit_type=UsageLimitType.QUESTION,
            limit=1,
            now=day2,
        )
        == 1
    )


def test_repo_limit_and_reindex_cooldown_enforced(db_session: Session) -> None:
    user = User(github_id=910_000_000 + (uuid4().int % 1_000_000), username="quota-owner")
    db_session.add(user)
    db_session.flush()

    repo1 = create_repository(
        db_session,
        owner_user_id=user.id,
        github_owner="pallets",
        github_name=f"repo1-{uuid4().hex[:6]}",
        default_branch="main",
    )
    create_repository(
        db_session,
        owner_user_id=user.id,
        github_owner="pallets",
        github_name=f"repo2-{uuid4().hex[:6]}",
        default_branch="main",
    )

    with pytest.raises(ConflictError) as limit_exc:
        check_repo_limit(db_session, owner_user_id=user.id, max_repos=2)
    assert limit_exc.value.code == ErrorCode.REPO_LIMIT_REACHED
    assert limit_exc.value.details == {"limit": 2}

    assert delete_repository_for_owner(db_session, repo_id=repo1.id, owner_user_id=user.id)
    check_repo_limit(db_session, owner_user_id=user.id, max_repos=2)

    # Re-index cooldown checks latest index job timestamp.
    remaining_repos = create_repository(
        db_session,
        owner_user_id=user.id,
        github_owner="pallets",
        github_name=f"repo3-{uuid4().hex[:6]}",
        default_branch="main",
    )
    job = create_job(db_session, repo_id=remaining_repos.id, job_type=JobType.INDEX_FULL)
    created_at = job.created_at

    with pytest.raises(RateLimitExceededError) as cooldown_exc:
        check_reindex_cooldown(
            db_session,
            repo_id=remaining_repos.id,
            cooldown_minutes=60,
            now=created_at + timedelta(minutes=10),
        )
    assert cooldown_exc.value.code == ErrorCode.REINDEX_COOLDOWN
    assert cooldown_exc.value.retry_after == 50 * 60

    check_reindex_cooldown(
        db_session,
        repo_id=remaining_repos.id,
        cooldown_minutes=60,
        now=created_at + timedelta(minutes=60),
    )
