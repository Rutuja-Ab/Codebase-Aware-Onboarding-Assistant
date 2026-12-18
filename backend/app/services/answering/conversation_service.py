"""Conversation lifecycle, citation lookup, feedback, and SSE streaming Q&A (API §7.5)."""

import asyncio
import base64
import json
import threading
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import ConflictError, ErrorCode, NotFoundError, ValidationDomainError
from app.models.citation import Citation
from app.models.enums import (
    MessageRole,
    MessageStatus,
    RepoStatus,
    UsageLimitType,
    UsageSubjectType,
)
from app.models.repository import Repository
from app.providers.embeddings.base import EmbeddingClient
from app.providers.errors import ProviderError
from app.providers.llm.base import LLMClient
from app.repositories.citations import (
    CitationCreateInput,
    create_citations_for_message,
    get_citation_for_caller,
    list_citations_for_messages,
)
from app.repositories.conversations import (
    create_conversation,
    get_first_user_messages_for_conversations,
    list_conversations_for_caller,
)
from app.repositories.feedback import list_feedback_for_messages, upsert_feedback
from app.repositories.messages import (
    create_message,
    get_message_for_caller,
    get_recent_messages_for_context,
    list_messages_for_conversation,
)
from app.repositories.repositories import get_repository_by_id_unscoped
from app.schemas.conversations import (
    CitationDetail,
    CitationSummary,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationSummary,
    CreateMessageRequest,
    FeedbackResponse,
    MessageSummary,
    PutFeedbackRequest,
)
from app.schemas.usage import (
    QuotaBucketResponse,
    RepoQuotaResponse,
    UsageLimitsPayload,
    UsageResponse,
)
from app.services.answering.citations import (
    ValidatedAnswer,
    build_citation_label,
    build_github_url,
    build_provisional_citations,
    validate_citations,
)
from app.services.answering.prompts import ANSWER_PROMPT_VERSION, build_answer_prompts
from app.services.answering.rewrite import rewrite_followup_question
from app.services.auth.identity import (
    CallerIdentity,
    authorize_conversation_owner,
    authorize_repo_read,
)
from app.services.auth.sessions import create_anonymous_session
from app.services.retrieval.assembler import AssembledContext
from app.services.retrieval.service import retrieve_context
from app.services.usage.service import (
    get_usage_summary,
    refund_daily_quota,
    refund_global_question_quota,
    reserve_daily_quota,
    reserve_global_question_quota,
)

_PREVIEW_MAX_CHARS = 120
_MAX_THREAD_MESSAGES_RETURNED = 200


class ConversationTurnTracker:
    """In-process guard ensuring at most one answer streams per conversation at a time."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active: set[uuid.UUID] = set()

    def try_acquire(self, conversation_id: uuid.UUID) -> bool:
        """Reserve conversation_id if idle; return False when another answer is active."""
        with self._lock:
            if conversation_id in self._active:
                return False
            self._active.add(conversation_id)
            return True

    def release(self, conversation_id: uuid.UUID) -> None:
        """Release conversation_id when streaming finishes, errors, or disconnects."""
        with self._lock:
            self._active.discard(conversation_id)


@dataclass(frozen=True, slots=True)
class PreparedQuestionStream:
    """Validated, quota-reserved state handed from the route into the SSE generator."""

    conversation_id: uuid.UUID
    repo_id: uuid.UUID
    repo_owner: str
    repo_name: str
    indexed_sha: str
    user_message_id: uuid.UUID
    assistant_message_id: uuid.UUID
    question: str
    source_types: list[str] | None
    path_prefix: str | None
    history_turns: list[tuple[str, str]]
    subject_type: UsageSubjectType
    subject_id: str
    caller_user_id: uuid.UUID | None
    client_ip_hash: str
    global_quota_reserved: bool = False


def _truncate_preview(text: str | None) -> str | None:
    if not text:
        return None
    collapsed = " ".join(text.split())
    if len(collapsed) <= _PREVIEW_MAX_CHARS:
        return collapsed
    return collapsed[: _PREVIEW_MAX_CHARS - 1].rstrip() + "…"


def _encode_cursor(created_at: datetime, conv_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{conv_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    padding = "=" * (-len(cursor) % 4)
    try:
        decoded = base64.urlsafe_b64decode((cursor + padding).encode("ascii")).decode("utf-8")
        ts_raw, id_raw = decoded.split("|", 1)
        return datetime.fromisoformat(ts_raw), uuid.UUID(id_raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid pagination cursor.",
        ) from exc


def _to_citation_summary(citation: Citation, *, repo: Repository) -> CitationSummary:
    return CitationSummary(
        id=citation.id,
        ordinal=citation.ordinal,
        label=citation.label,
        source_type=citation.source_type,
        file_path=citation.file_path,
        start_line=citation.start_line,
        end_line=citation.end_line,
        commit_sha=citation.commit_sha,
        issue_number=citation.issue_number,
        github_url=build_github_url(
            repo_owner=repo.github_owner,
            repo_name=repo.github_name,
            indexed_sha=repo.indexed_sha,
            source_type=citation.source_type,
            file_path=citation.file_path,
            start_line=citation.start_line,
            end_line=citation.end_line,
            commit_sha=citation.commit_sha,
            issue_number=citation.issue_number,
        ),
    )


def _format_sse_event(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


def _build_usage_payload(
    session: Session,
    *,
    prepared: PreparedQuestionStream,
    settings: Settings,
) -> dict[str, Any]:
    summary = get_usage_summary(
        session,
        user_id=prepared.caller_user_id,
        client_ip_hash=prepared.client_ip_hash,
        max_questions_per_day=settings.max_questions_per_day,
        max_guides_per_day=settings.max_guides_per_day,
        max_anon_questions_per_ip_per_day=settings.max_anon_questions_per_ip_per_day,
        max_repos_per_user=settings.max_repos_per_user,
    )
    response = UsageResponse(
        day=summary.day,
        resets_at=summary.resets_at,
        limits=UsageLimitsPayload(
            question=QuotaBucketResponse(
                limit=summary.question.limit,
                used=summary.question.used,
                remaining=summary.question.remaining,
            ),
            guide=(
                QuotaBucketResponse(
                    limit=summary.guide.limit,
                    used=summary.guide.used,
                    remaining=summary.guide.remaining,
                )
                if summary.guide is not None
                else None
            ),
        ),
        repos=(
            RepoQuotaResponse(limit=summary.repos.limit, used=summary.repos.used)
            if summary.repos is not None
            else None
        ),
    )
    return response.model_dump(mode="json")


def create_repo_conversation(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller: CallerIdentity,
    anon_session_hours: int = 24,
) -> tuple[ConversationSummary, str | None]:
    """Create a conversation on repo_id, minting an anonymous session cookie if unauthenticated."""
    repo = authorize_repo_read(session, repo_id=repo_id, caller=caller, allow_sample=True)

    new_cookie_token: str | None = None
    owner_user_id = caller.user_id
    owner_session_id = caller.session_id

    if owner_user_id is None and owner_session_id is None:
        raw_token, anon_session = create_anonymous_session(
            session,
            lifetime_hours=anon_session_hours,
        )
        new_cookie_token = raw_token
        owner_session_id = anon_session.session_id

    conv = create_conversation(
        session,
        repo_id=repo.id,
        user_id=owner_user_id,
        session_id=owner_session_id,
    )
    return (
        ConversationSummary(
            id=conv.id,
            repo_id=conv.repo_id,
            preview=None,
            created_at=conv.created_at,
        ),
        new_cookie_token,
    )


def list_repo_conversations(
    session: Session,
    *,
    repo_id: uuid.UUID,
    caller: CallerIdentity,
    limit: int = 20,
    cursor: str | None = None,
) -> ConversationListResponse:
    """List the caller's conversations on repo_id, newest first."""
    authorize_repo_read(session, repo_id=repo_id, caller=caller, allow_sample=True)
    cursor_created_at: datetime | None = None
    cursor_id: uuid.UUID | None = None
    if cursor is not None:
        cursor_created_at, cursor_id = _decode_cursor(cursor)

    rows = list_conversations_for_caller(
        session,
        repo_id=repo_id,
        caller_user_id=caller.user_id,
        caller_session_id=caller.session_id,
        limit=limit + 1,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
    )
    has_more = len(rows) > limit
    page = rows[:limit]
    previews = get_first_user_messages_for_conversations(
        session,
        conversation_ids=[item.id for item in page],
    )
    next_cursor = _encode_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
    return ConversationListResponse(
        items=[
            ConversationSummary(
                id=item.id,
                repo_id=item.repo_id,
                preview=_truncate_preview(previews.get(item.id)),
                created_at=item.created_at,
            )
            for item in page
        ],
        next_cursor=next_cursor,
    )


def get_conversation_detail(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    caller: CallerIdentity,
) -> ConversationDetailResponse:
    """Return conversation metadata, up to 200 messages oldest first, citations, and feedback."""
    conv = authorize_conversation_owner(session, conversation_id=conversation_id, caller=caller)
    repo = get_repository_by_id_unscoped(session, repo_id=conv.repo_id)
    if repo is None:
        raise NotFoundError("Conversation not found")

    messages = list_messages_for_conversation(
        session,
        conversation_id=conv.id,
        limit=_MAX_THREAD_MESSAGES_RETURNED,
    )
    msg_ids = [msg.id for msg in messages]
    citations_by_msg = list_citations_for_messages(session, message_ids=msg_ids)
    feedback_by_msg = list_feedback_for_messages(session, message_ids=msg_ids)

    first_user_msg = next(
        (msg.content for msg in messages if msg.role == MessageRole.USER.value),
        None,
    )
    return ConversationDetailResponse(
        conversation=ConversationSummary(
            id=conv.id,
            repo_id=conv.repo_id,
            preview=_truncate_preview(first_user_msg),
            created_at=conv.created_at,
        ),
        messages=[
            MessageSummary(
                id=msg.id,
                conversation_id=msg.conversation_id,
                role=msg.role,
                content=msg.content,
                status=msg.status,
                partially_unsupported=msg.partially_unsupported,
                citations=[
                    _to_citation_summary(cit, repo=repo)
                    for cit in citations_by_msg.get(msg.id, [])
                ],
                my_feedback=feedback_by_msg.get(msg.id),
                created_at=msg.created_at,
            )
            for msg in messages
        ],
    )


def get_citation_detail_for_caller(
    session: Session,
    *,
    citation_id: uuid.UUID,
    caller: CallerIdentity,
) -> CitationDetail:
    """Return full citation snippet authorized through its parent message or complete guide."""
    found = get_citation_for_caller(
        session,
        citation_id=citation_id,
        caller_user_id=caller.user_id,
        caller_session_id=caller.session_id,
    )
    if found is None:
        raise NotFoundError("Citation not found")
    citation, repo = found
    summary = _to_citation_summary(citation, repo=repo)
    return CitationDetail(
        **summary.model_dump(),
        snippet=citation.snippet,
    )


def put_message_feedback(
    session: Session,
    *,
    message_id: uuid.UUID,
    caller: CallerIdentity,
    payload: PutFeedbackRequest,
) -> FeedbackResponse:
    """Create or replace feedback on an assistant message owned by the caller."""
    found = get_message_for_caller(
        session,
        message_id=message_id,
        caller_user_id=caller.user_id,
        caller_session_id=caller.session_id,
    )
    if found is None:
        raise NotFoundError("Message not found")
    message, _conv, _repo = found
    if message.role != MessageRole.ASSISTANT.value:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Feedback is only allowed on assistant messages.",
        )

    row = upsert_feedback(
        session,
        message_id=message.id,
        rating=payload.rating.value,
        comment=payload.comment,
    )
    return FeedbackResponse(
        message_id=row.message_id,
        rating=row.rating,
        comment=row.comment,
        created_at=row.created_at,
    )


def prepare_question_stream(
    session: Session,
    *,
    conversation_id: uuid.UUID,
    caller: CallerIdentity,
    payload: CreateMessageRequest,
    client_ip_hash: str,
    settings: Settings,
    tracker: ConversationTurnTracker,
) -> PreparedQuestionStream:
    """Run all synchronous preconditions, reserve quota, and persist the user turn."""
    conv = authorize_conversation_owner(session, conversation_id=conversation_id, caller=caller)
    repo = get_repository_by_id_unscoped(session, repo_id=conv.repo_id)
    if repo is None:
        raise NotFoundError("Repository not found")

    if repo.status != RepoStatus.READY.value or not repo.indexed_sha:
        raise ConflictError(
            code=ErrorCode.REPO_NOT_READY,
            message="Repository must finish indexing before asking questions.",
        )

    if (
        repo.embedding_model != settings.embedding_model
        or repo.embedding_dim != settings.embedding_dim
    ):
        raise ConflictError(
            code=ErrorCode.REPO_REINDEX_REQUIRED,
            message="Repository index uses an outdated embedding model and must be re-indexed.",
        )

    if not tracker.try_acquire(conv.id):
        raise ConflictError(
            code=ErrorCode.CONVERSATION_BUSY,
            message="Another answer is already streaming in this conversation.",
        )

    try:
        prior_messages = get_recent_messages_for_context(
            session,
            conversation_id=conv.id,
            limit=settings.max_thread_context_messages,
        )
        history_turns = [(msg.role, msg.content) for msg in prior_messages]

        if caller.user_id is not None:
            subject_type = UsageSubjectType.USER
            subject_id = str(caller.user_id)
            limit = settings.max_questions_per_day
        else:
            subject_type = UsageSubjectType.IP
            subject_id = client_ip_hash
            limit = settings.max_anon_questions_per_ip_per_day

        global_reserved = reserve_global_question_quota(
            session,
            limit=settings.max_global_questions_per_day,
        )
        reserve_daily_quota(
            session,
            subject_type=subject_type,
            subject_id=subject_id,
            limit_type=UsageLimitType.QUESTION,
            limit=limit,
        )

        user_msg = create_message(
            session,
            conversation_id=conv.id,
            role=MessageRole.USER.value,
            content=payload.content,
            status=MessageStatus.COMPLETE.value,
        )
        session.commit()

        return PreparedQuestionStream(
            conversation_id=conv.id,
            repo_id=repo.id,
            repo_owner=repo.github_owner,
            repo_name=repo.github_name,
            indexed_sha=repo.indexed_sha,
            user_message_id=user_msg.id,
            assistant_message_id=uuid.uuid4(),
            question=payload.content,
            source_types=(
                [item.value for item in payload.filters.source_types]
                if payload.filters and payload.filters.source_types
                else None
            ),
            path_prefix=payload.filters.path_prefix if payload.filters else None,
            history_turns=history_turns,
            subject_type=subject_type,
            subject_id=subject_id,
            caller_user_id=caller.user_id,
            client_ip_hash=client_ip_hash,
            global_quota_reserved=global_reserved,
        )
    except Exception:
        session.rollback()
        tracker.release(conv.id)
        raise


def _persist_assistant_message_with_citations(
    session: Session,
    *,
    prepared: PreparedQuestionStream,
    validated: ValidatedAnswer,
    status: str,
    model_name: str | None,
    first_token_ms: int | None,
    latency_ms: int,
    context: AssembledContext,
    settings: Settings,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    row = create_message(
        session,
        conversation_id=prepared.conversation_id,
        role=MessageRole.ASSISTANT.value,
        content=validated.text,
        message_id=prepared.assistant_message_id,
        status=status,
        partially_unsupported=validated.partially_unsupported,
        model=model_name,
        prompt_version=ANSWER_PROMPT_VERSION,
        first_token_ms=first_token_ms,
        latency_ms=latency_ms,
        retrieval_trace=asdict(context.trace),
    )

    citation_inputs = [
        CitationCreateInput(
            ordinal=item.handle,
            label=item.label
            or build_citation_label(
                source_type=item.source_type,
                file_path=item.file_path,
                start_line=item.start_line,
                end_line=item.end_line,
                symbol_name=item.symbol_name,
                commit_sha=item.commit_sha,
                issue_number=item.issue_number,
            ),
            source_type=item.source_type,
            file_path=item.file_path,
            start_line=item.start_line,
            end_line=item.end_line,
            commit_sha=item.commit_sha,
            issue_number=item.issue_number,
            snippet=item.snippet,
        )
        for item in validated.citations
    ]
    saved_citations = create_citations_for_message(
        session,
        message_id=row.id,
        items=citation_inputs,
    )
    serialized_citations = [
        CitationSummary(
            id=saved.id,
            ordinal=saved.ordinal,
            label=saved.label,
            source_type=saved.source_type,
            file_path=saved.file_path,
            start_line=saved.start_line,
            end_line=saved.end_line,
            commit_sha=saved.commit_sha,
            issue_number=saved.issue_number,
            github_url=build_github_url(
                repo_owner=prepared.repo_owner,
                repo_name=prepared.repo_name,
                indexed_sha=prepared.indexed_sha,
                source_type=saved.source_type,
                file_path=saved.file_path,
                start_line=saved.start_line,
                end_line=saved.end_line,
                commit_sha=saved.commit_sha,
                issue_number=saved.issue_number,
            ),
        ).model_dump(mode="json")
        for saved in saved_citations
    ]
    usage_payload = _build_usage_payload(session, prepared=prepared, settings=settings)
    session.commit()
    return serialized_citations, usage_payload


def _refund_question_quota(
    session_factory: sessionmaker[Session],
    *,
    prepared: PreparedQuestionStream,
) -> None:
    with session_factory() as db:
        refund_daily_quota(
            db,
            subject_type=prepared.subject_type,
            subject_id=prepared.subject_id,
            limit_type=UsageLimitType.QUESTION,
        )
        if prepared.global_quota_reserved:
            refund_global_question_quota(db)
        db.commit()


def _retrieve_with_rewrite_sync(
    session_factory: sessionmaker[Session],
    *,
    prepared: PreparedQuestionStream,
    embedder: EmbeddingClient,
    llm: LLMClient,
    settings: Settings,
) -> AssembledContext:
    effective_query = rewrite_followup_question(
        question=prepared.question,
        history_turns=prepared.history_turns,
        llm=llm,
    )
    with session_factory() as db:
        return retrieve_context(
            db,
            repo_id=prepared.repo_id,
            query=effective_query,
            embedder=embedder,
            top_k_vector=settings.retr_top_k_vector,
            top_k_keyword=settings.retr_top_k_keyword,
            top_k_symbol=settings.retr_top_k_keyword,
            context_token_budget=settings.retr_context_token_budget,
            source_types=prepared.source_types,
            path_prefix=prepared.path_prefix,
        )


def _finalize_incomplete_or_refund(
    session_factory: sessionmaker[Session],
    *,
    prepared: PreparedQuestionStream,
    partial_text: str,
    context: AssembledContext | None,
    model_name: str | None,
    first_token_ms: int | None,
    started: float,
    settings: Settings,
) -> None:
    if partial_text and context is not None:
        validated = validate_citations(
            partial_text,
            context,
            repo_owner=prepared.repo_owner,
            repo_name=prepared.repo_name,
            indexed_sha=prepared.indexed_sha,
        )
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        with session_factory() as db:
            _persist_assistant_message_with_citations(
                db,
                prepared=prepared,
                validated=validated,
                status=MessageStatus.INCOMPLETE.value,
                model_name=model_name,
                first_token_ms=first_token_ms,
                latency_ms=latency_ms,
                context=context,
                settings=settings,
            )
    else:
        _refund_question_quota(session_factory, prepared=prepared)


async def stream_question_sse(
    *,
    request: Request,
    session_factory: sessionmaker[Session],
    prepared: PreparedQuestionStream,
    embedder: EmbeddingClient,
    llm: LLMClient,
    settings: Settings,
    tracker: ConversationTurnTracker,
) -> AsyncIterator[str]:
    """Stream SSE events for an accepted question, persisting citations/partial answers safely."""
    started = time.monotonic()
    first_token_ms: int | None = None
    parts: list[str] = []
    context: AssembledContext | None = None
    resolved_model = (
        getattr(llm, "model_name", None)
        or getattr(llm, "model", None)
        or settings.llm_model
        or None
    )
    completed_cleanly = False
    cancel_event = threading.Event()

    try:
        yield _format_sse_event(
            "start",
            {
                "user_message_id": str(prepared.user_message_id),
                "assistant_message_id": str(prepared.assistant_message_id),
            },
        )
        yield _format_sse_event("status", {"phase": "retrieving"})

        try:
            context = await asyncio.to_thread(
                _retrieve_with_rewrite_sync,
                session_factory,
                prepared=prepared,
                embedder=embedder,
                llm=llm,
                settings=settings,
            )
        except ProviderError as exc:
            _refund_question_quota(session_factory, prepared=prepared)
            completed_cleanly = True
            yield _format_sse_event(
                "error",
                {
                    "code": exc.code.value,
                    "message": exc.message,
                    "retryable": exc.is_transient,
                    "partial": False,
                },
            )
            return
        except Exception:
            _refund_question_quota(session_factory, prepared=prepared)
            completed_cleanly = True
            yield _format_sse_event(
                "error",
                {
                    "code": ErrorCode.INTERNAL_ERROR.value,
                    "message": "An unexpected error occurred during retrieval.",
                    "retryable": False,
                    "partial": False,
                },
            )
            return

        provisional = build_provisional_citations(
            context,
            repo_owner=prepared.repo_owner,
            repo_name=prepared.repo_name,
            indexed_sha=prepared.indexed_sha,
        )
        yield _format_sse_event("sources", {"items": provisional})
        yield _format_sse_event("status", {"phase": "generating"})

        system_prompt, user_prompt = build_answer_prompts(prepared.question, context)
        loop = asyncio.get_running_loop()
        event_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

        def _pump_llm_stream() -> None:
            try:
                for piece in llm.stream(system_prompt=system_prompt, user_prompt=user_prompt):
                    if cancel_event.is_set():
                        return
                    loop.call_soon_threadsafe(event_queue.put_nowait, ("token", piece))
                loop.call_soon_threadsafe(event_queue.put_nowait, ("done", None))
            except Exception as exc:  # noqa: BLE001 - forwarded explicitly on the SSE stream
                if not cancel_event.is_set():
                    loop.call_soon_threadsafe(event_queue.put_nowait, ("error", exc))

        threading.Thread(target=_pump_llm_stream, daemon=True).start()

        keepalive_timeout = float(settings.stream_keepalive_seconds)
        deadline = started + float(settings.stream_max_seconds)

        while True:
            if await request.is_disconnected():
                cancel_event.set()
                _finalize_incomplete_or_refund(
                    session_factory,
                    prepared=prepared,
                    partial_text="".join(parts),
                    context=context,
                    model_name=str(resolved_model) if resolved_model else None,
                    first_token_ms=first_token_ms,
                    started=started,
                    settings=settings,
                )
                completed_cleanly = True
                return

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                cancel_event.set()
                partial_text = "".join(parts)
                _finalize_incomplete_or_refund(
                    session_factory,
                    prepared=prepared,
                    partial_text=partial_text,
                    context=context,
                    model_name=str(resolved_model) if resolved_model else None,
                    first_token_ms=first_token_ms,
                    started=started,
                    settings=settings,
                )
                completed_cleanly = True
                yield _format_sse_event(
                    "error",
                    {
                        "code": ErrorCode.UPSTREAM_TIMEOUT.value,
                        "message": "Answer generation exceeded maximum stream duration.",
                        "retryable": True,
                        "partial": bool(parts),
                    },
                )
                return

            try:
                kind, value = await asyncio.wait_for(
                    event_queue.get(),
                    timeout=min(keepalive_timeout, remaining),
                )
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue

            if kind == "token":
                if first_token_ms is None:
                    first_token_ms = max(0, int((time.monotonic() - started) * 1000))
                parts.append(value)
                yield _format_sse_event("token", {"text": value})
                continue

            if kind == "error":
                cancel_event.set()
                partial_text = "".join(parts)
                _finalize_incomplete_or_refund(
                    session_factory,
                    prepared=prepared,
                    partial_text=partial_text,
                    context=context,
                    model_name=str(resolved_model) if resolved_model else None,
                    first_token_ms=first_token_ms,
                    started=started,
                    settings=settings,
                )
                completed_cleanly = True
                if isinstance(value, ProviderError):
                    err_code = value.code.value
                    err_msg = value.message
                    retryable = value.is_transient
                else:
                    err_code = ErrorCode.INTERNAL_ERROR.value
                    err_msg = "An unexpected error occurred during answer generation."
                    retryable = False
                yield _format_sse_event(
                    "error",
                    {
                        "code": err_code,
                        "message": err_msg,
                        "retryable": retryable,
                        "partial": bool(parts),
                    },
                )
                return

            if kind == "done":
                break

        raw_text = "".join(parts)
        validated = validate_citations(
            raw_text,
            context,
            repo_owner=prepared.repo_owner,
            repo_name=prepared.repo_name,
            indexed_sha=prepared.indexed_sha,
        )
        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        with session_factory() as db:
            saved_citations, usage_payload = _persist_assistant_message_with_citations(
                db,
                prepared=prepared,
                validated=validated,
                status=MessageStatus.COMPLETE.value,
                model_name=str(resolved_model) if resolved_model else None,
                first_token_ms=first_token_ms,
                latency_ms=latency_ms,
                context=context,
                settings=settings,
            )
        completed_cleanly = True
        yield _format_sse_event(
            "done",
            {
                "message_id": str(prepared.assistant_message_id),
                "content": validated.text,
                "citations": saved_citations,
                "partially_unsupported": validated.partially_unsupported,
                "status": MessageStatus.COMPLETE.value,
                "usage": usage_payload,
            },
        )
    except asyncio.CancelledError:
        cancel_event.set()
        if not completed_cleanly:
            _finalize_incomplete_or_refund(
                session_factory,
                prepared=prepared,
                partial_text="".join(parts),
                context=context,
                model_name=str(resolved_model) if resolved_model else None,
                first_token_ms=first_token_ms,
                started=started,
                settings=settings,
            )
            completed_cleanly = True
        raise
    finally:
        cancel_event.set()
        if not completed_cleanly:
            _finalize_incomplete_or_refund(
                session_factory,
                prepared=prepared,
                partial_text="".join(parts),
                context=context,
                model_name=str(resolved_model) if resolved_model else None,
                first_token_ms=first_token_ms,
                started=started,
                settings=settings,
            )
        tracker.release(prepared.conversation_id)
