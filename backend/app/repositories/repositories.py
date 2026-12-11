"""Identity-aware repository queries for the repositories table (DATABASE §7)."""

import uuid

from sqlalchemy import desc, func, or_, select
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


def get_or_create_system_repository(
    session: Session,
    *,
    github_owner: str,
    github_name: str,
    default_branch: str,
    is_sample: bool = False,
    chunking_strategy: ChunkingStrategy = ChunkingStrategy.AST,
) -> Repository:
    """Fetch or create a system-owned repository (owner_user_id IS NULL, CLI/eval only)."""
    stmt = select(Repository).where(
        Repository.owner_user_id.is_(None),
        func.lower(Repository.github_owner) == github_owner.lower(),
        func.lower(Repository.github_name) == github_name.lower(),
        Repository.chunking_strategy == chunking_strategy.value,
    )
    existing = session.scalar(stmt)
    if existing is not None:
        return existing

    repo = Repository(
        owner_user_id=None,
        is_sample=is_sample,
        chunking_strategy=chunking_strategy.value,
        github_owner=github_owner,
        github_name=github_name,
        default_branch=default_branch,
        status=RepoStatus.QUEUED.value,
    )
    session.add(repo)
    session.flush()
    return repo


def mark_repository_indexing(session: Session, *, repo: Repository) -> Repository:
    """Transition a never-ready repository to indexing (leave ready repos queryable)."""
    if repo.status != RepoStatus.READY.value:
        repo.status = RepoStatus.INDEXING.value
        session.flush()
    return repo


def mark_repository_failed_if_never_ready(
    session: Session,
    *,
    repo: Repository,
    error_summary: str,
) -> Repository:
    """Mark a repo failed only if it has never had a published index (DATABASE §3.4)."""
    if repo.indexed_sha is None:
        repo.status = RepoStatus.FAILED.value
        repo.error_summary = error_summary
        session.flush()
    return repo
