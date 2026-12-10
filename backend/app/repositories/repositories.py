"""Identity-aware repository queries for the repositories table (DATABASE §7)."""

import uuid

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.models.enums import ChunkingStrategy, RepoStatus
from app.models.repository import Repository


def get_repository_for_caller(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller_user_id: uuid.UUID | None,
    allow_sample: bool = True,
) -> Repository | None:
    """Fetch a repository only if owned by caller_user_id or (if allowed) is_sample.

    Non-owner and non-sample system repos return None (mapped to 404 at API layer).
    """
    predicates = []
    if caller_user_id is not None:
        predicates.append(Repository.owner_user_id == caller_user_id)
    if allow_sample:
        predicates.append(Repository.is_sample.is_(True))
    if not predicates:
        return None

    stmt = select(Repository).where(Repository.id == repo_id, or_(*predicates))
    return session.scalar(stmt)


def list_repositories_for_owner(
    session: Session,
    *,
    owner_user_id: uuid.UUID,
    limit: int = 20,
) -> list[Repository]:
    """List repositories owned by owner_user_id, newest first."""
    stmt = (
        select(Repository)
        .where(Repository.owner_user_id == owner_user_id)
        .order_by(desc(Repository.created_at))
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def get_sample_repository(session: Session) -> Repository | None:
    """Fetch the single public sample repository, if seeded."""
    stmt = select(Repository).where(Repository.is_sample.is_(True))
    return session.scalar(stmt)


def create_repository(
    session: Session,
    *,
    owner_user_id: uuid.UUID,
    github_owner: str,
    github_name: str,
    default_branch: str,
) -> Repository:
    """Create a user-owned AST repository in queued status."""
    repo = Repository(
        owner_user_id=owner_user_id,
        is_sample=False,
        chunking_strategy=ChunkingStrategy.AST.value,
        github_owner=github_owner,
        github_name=github_name,
        default_branch=default_branch,
        status=RepoStatus.QUEUED.value,
    )
    session.add(repo)
    session.flush()
    return repo


def delete_repository_for_owner(
    session: Session,
    *,
    repo_id: uuid.UUID,
    owner_user_id: uuid.UUID,
) -> bool:
    """Hard-delete a repository only if owned by owner_user_id. Returns True if deleted."""
    repo = get_repository_for_caller(
        session,
        repo_id=repo_id,
        caller_user_id=owner_user_id,
        allow_sample=False,
    )
    if repo is None:
        return False
    session.delete(repo)
    session.flush()
    return True
