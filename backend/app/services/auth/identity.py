"""Server-side caller identity and resource authorization."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError, UnauthenticatedError
from app.models import Conversation, Job, Repository
from app.repositories.conversations import get_conversation_for_caller
from app.repositories.jobs import get_job_for_owner
from app.repositories.repositories import get_repository_for_caller


@dataclass(frozen=True, slots=True)
class CallerIdentity:
    user_id: UUID | None = None
    session_id: UUID | None = None

    @property
    def is_authenticated(self) -> bool:
        return self.user_id is not None


def require_authenticated_user(caller: CallerIdentity) -> UUID:
    if caller.user_id is None:
        raise UnauthenticatedError("Authentication required")
    return caller.user_id


def require_session(caller: CallerIdentity) -> CallerIdentity:
    if caller.session_id is None:
        raise UnauthenticatedError("Session required")
    return caller


def authorize_repo_read(
    session: Session,
    *,
    repo_id: UUID,
    caller: CallerIdentity,
    allow_sample: bool = True,
) -> Repository:
    repo = get_repository_for_caller(
        session,
        repo_id=repo_id,
        caller_user_id=caller.user_id,
        allow_sample=allow_sample,
    )

    if repo is None:
        raise NotFoundError("Repository not found")

    return repo


def authorize_repo_owner(
    session: Session,
    *,
    repo_id: UUID,
    caller: CallerIdentity,
) -> Repository:
    user_id = require_authenticated_user(caller)

    repo = get_repository_for_caller(
        session,
        repo_id=repo_id,
        caller_user_id=user_id,
        allow_sample=False,
    )

    if repo is None:
        raise NotFoundError("Repository not found")

    return repo


def authorize_job_owner(
    session: Session,
    *,
    job_id: UUID,
    caller: CallerIdentity,
) -> Job:
    user_id = require_authenticated_user(caller)

    job = get_job_for_owner(
        session,
        job_id=job_id,
        caller_user_id=user_id,
    )

    if job is None:
        raise NotFoundError("Job not found")

    return job


def authorize_conversation_owner(
    session: Session,
    *,
    conversation_id: UUID,
    caller: CallerIdentity,
) -> Conversation:
    """Authorize access to a conversation (signed-in owner or owning anonymous session)."""
    conversation = get_conversation_for_caller(
        session,
        conversation_id=conversation_id,
        caller_user_id=caller.user_id,
        caller_session_id=caller.session_id,
    )
    if conversation is None:
        raise NotFoundError("Conversation not found")
    return conversation
