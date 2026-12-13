"""Identity-aware queries for the citations table (DATABASE §3.9, §7)."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.citation import Citation
from app.models.conversation import Conversation
from app.models.enums import GuideStatus
from app.models.message import Message
from app.models.onboarding_guide import OnboardingGuide
from app.models.repository import Repository


@dataclass(frozen=True, slots=True)
class CitationCreateInput:
    """Frozen citation payload persisted for an assistant message or guide."""

    ordinal: int
    label: str
    source_type: str
    file_path: str | None
    start_line: int | None
    end_line: int | None
    commit_sha: str | None
    issue_number: int | None
    snippet: str


def create_citations_for_message(
    session: Session,
    *,
    message_id: uuid.UUID,
    items: Sequence[CitationCreateInput],
) -> list[Citation]:
    """Insert frozen citation snapshots attached to message_id."""
    rows = [
        Citation(
            message_id=message_id,
            guide_id=None,
            ordinal=item.ordinal,
            label=item.label,
            source_type=item.source_type,
            file_path=item.file_path,
            start_line=item.start_line,
            end_line=item.end_line,
            commit_sha=item.commit_sha,
            issue_number=item.issue_number,
            snippet=item.snippet,
        )
        for item in items
    ]
    if not rows:
        return []
    session.add_all(rows)
    session.flush()
    return rows


def create_citations_for_guide(
    session: Session,
    *,
    guide_id: uuid.UUID,
    items: Sequence[CitationCreateInput],
) -> list[Citation]:
    """Insert frozen citation snapshots attached to guide_id."""
    rows = [
        Citation(
            message_id=None,
            guide_id=guide_id,
            ordinal=item.ordinal,
            label=item.label,
            source_type=item.source_type,
            file_path=item.file_path,
            start_line=item.start_line,
            end_line=item.end_line,
            commit_sha=item.commit_sha,
            issue_number=item.issue_number,
            snippet=item.snippet,
        )
        for item in items
    ]
    if not rows:
        return []
    session.add_all(rows)
    session.flush()
    return rows


def list_citations_for_messages(
    session: Session,
    *,
    message_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[Citation]]:
    """Fetch citations keyed by message_id in ascending ordinal order."""
    if not message_ids:
        return {}

    stmt = (
        select(Citation)
        .where(Citation.message_id.in_(list(message_ids)))
        .order_by(Citation.message_id, Citation.ordinal.asc())
    )
    grouped: dict[uuid.UUID, list[Citation]] = {}
    for citation in session.scalars(stmt).all():
        if citation.message_id is not None:
            grouped.setdefault(citation.message_id, []).append(citation)
    return grouped


def get_citation_for_caller(
    session: Session,
    *,
    citation_id: uuid.UUID,
    caller_user_id: uuid.UUID | None,
    caller_session_id: uuid.UUID | None,
) -> tuple[Citation, Repository] | None:
    """Fetch a citation only if authorized via its parent message or complete guide."""
    if caller_user_id is not None:
        msg_stmt = (
            select(Citation, Repository)
            .join(Message, Citation.message_id == Message.id)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .join(Repository, Conversation.repo_id == Repository.id)
            .where(
                Citation.id == citation_id,
                Conversation.user_id == caller_user_id,
                or_(
                    Repository.owner_user_id == caller_user_id,
                    Repository.is_sample.is_(True),
                ),
            )
        )
        row = session.execute(msg_stmt).first()
        if row is not None:
            return row[0], row[1]

        guide_stmt = (
            select(Citation, Repository)
            .join(OnboardingGuide, Citation.guide_id == OnboardingGuide.id)
            .join(Repository, OnboardingGuide.repo_id == Repository.id)
            .where(
                Citation.id == citation_id,
                OnboardingGuide.status == GuideStatus.COMPLETE.value,
                Repository.owner_user_id == caller_user_id,
            )
        )
        guide_row = session.execute(guide_stmt).first()
        return (guide_row[0], guide_row[1]) if guide_row is not None else None

    if caller_session_id is not None:
        anon_stmt = (
            select(Citation, Repository)
            .join(Message, Citation.message_id == Message.id)
            .join(Conversation, Message.conversation_id == Conversation.id)
            .join(Repository, Conversation.repo_id == Repository.id)
            .where(
                Citation.id == citation_id,
                Conversation.session_id == caller_session_id,
                Repository.is_sample.is_(True),
            )
        )
        anon_row = session.execute(anon_stmt).first()
        return (anon_row[0], anon_row[1]) if anon_row is not None else None

    return None
