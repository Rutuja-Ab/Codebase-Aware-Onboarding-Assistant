"""Identity-aware queries and completion lifecycle for onboarding_guides (DATABASE §3.11, §7, §9.2)."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.citation import Citation
from app.models.enums import GuideStatus
from app.models.job import Job
from app.models.onboarding_guide import OnboardingGuide
from app.models.repository import Repository
from app.repositories.jobs import succeed_job


def get_next_guide_version(session: Session, *, repo_id: uuid.UUID) -> int:
    """Return max(version) + 1 for repo_id (safe under one-active-job-per-repo guarantee)."""
    current_max = session.scalar(
        select(func.coalesce(func.max(OnboardingGuide.version), 0)).where(
            OnboardingGuide.repo_id == repo_id
        )
    )
    return int(current_max or 0) + 1


def create_onboarding_guide(
    session: Session,
    *,
    repo_id: uuid.UUID,
    version: int,
    indexed_sha: str,
) -> OnboardingGuide:
    """Create a new onboarding guide row in 'generating' state."""
    guide = OnboardingGuide(
        repo_id=repo_id,
        version=version,
        indexed_sha=indexed_sha,
        status=GuideStatus.GENERATING.value,
        content_md="",
    )
    session.add(guide)
    session.flush()
    return guide


def get_guide_by_id_unscoped(
    session: Session,
    *,
    guide_id: uuid.UUID,
) -> OnboardingGuide | None:
    """Internal worker lookup by primary key (never expose directly on HTTP routes)."""
    return session.scalar(select(OnboardingGuide).where(OnboardingGuide.id == guide_id))


def list_complete_guides_for_owner(
    session: Session,
    *,
    repo_id: uuid.UUID,
    owner_user_id: uuid.UUID,
    limit: int = 3,
) -> list[OnboardingGuide]:
    """List complete guide versions for an owned repo, newest first (DATABASE §7, API §7.6)."""
    stmt = (
        select(OnboardingGuide)
        .join(Repository, OnboardingGuide.repo_id == Repository.id)
        .where(
            OnboardingGuide.repo_id == repo_id,
            Repository.owner_user_id == owner_user_id,
            OnboardingGuide.status == GuideStatus.COMPLETE.value,
        )
        .order_by(OnboardingGuide.version.desc())
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def get_complete_guide_for_owner(
    session: Session,
    *,
    guide_id: uuid.UUID,
    owner_user_id: uuid.UUID,
) -> tuple[OnboardingGuide, Repository] | None:
    """Fetch a complete guide only if owned by owner_user_id (generating guides return None -> 404)."""
    stmt = (
        select(OnboardingGuide, Repository)
        .join(Repository, OnboardingGuide.repo_id == Repository.id)
        .where(
            OnboardingGuide.id == guide_id,
            Repository.owner_user_id == owner_user_id,
            OnboardingGuide.status == GuideStatus.COMPLETE.value,
        )
    )
    row = session.execute(stmt).first()
    return (row[0], row[1]) if row is not None else None


def list_citations_for_guide(session: Session, *, guide_id: uuid.UUID) -> list[Citation]:
    """Return guide citations ordered by ascending ordinal."""
    stmt = (
        select(Citation)
        .where(Citation.guide_id == guide_id)
        .order_by(Citation.ordinal.asc())
    )
    return list(session.scalars(stmt).all())


def get_max_citation_ordinal_for_guide(session: Session, *, guide_id: uuid.UUID) -> int:
    """Return highest citation ordinal already persisted for guide_id (0 when empty)."""
    current = session.scalar(
        select(func.coalesce(func.max(Citation.ordinal), 0)).where(Citation.guide_id == guide_id)
    )
    return int(current or 0)


def complete_guide_and_prune(
    session: Session,
    *,
    guide: OnboardingGuide,
    job: Job,
    max_complete_versions: int = 3,
) -> None:
    """Atomically finalize guide, prune older complete versions beyond latest 3, and succeed job."""
    guide.status = GuideStatus.COMPLETE.value
    guide.completed_at = datetime.now(UTC)
    session.flush()

    complete_ids = list(
        session.scalars(
            select(OnboardingGuide.id)
            .where(
                OnboardingGuide.repo_id == guide.repo_id,
                OnboardingGuide.status == GuideStatus.COMPLETE.value,
            )
            .order_by(OnboardingGuide.version.desc())
        ).all()
    )
    stale_ids = complete_ids[max_complete_versions:]
    if stale_ids:
        session.execute(delete(OnboardingGuide).where(OnboardingGuide.id.in_(stale_ids)))

    succeed_job(session, job=job)
