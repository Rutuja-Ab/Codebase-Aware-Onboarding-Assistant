"""Conversations, streamed Q&A, citation inspection, and feedback routes (API §4.4, §7.5)."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import StreamingResponse

from app.api.dependencies import (
    SESSION_COOKIE_NAME,
    CallerIdentityDep,
    ConversationTrackerDep,
    DbSessionDep,
    EmbeddingClientDep,
    LLMClientDep,
    SettingsDep,
    cookie_secure_flag,
    get_client_ip_hash,
)
from app.schemas.conversations import (
    CitationDetail,
    ConversationDetailResponse,
    ConversationListResponse,
    ConversationSummary,
    CreateMessageRequest,
    FeedbackResponse,
    PutFeedbackRequest,
)
from app.services.answering.conversation_service import (
    create_repo_conversation,
    get_citation_detail_for_caller,
    get_conversation_detail,
    list_repo_conversations,
    prepare_question_stream,
    put_message_feedback,
    stream_question_sse,
)


def build_conversations_router() -> APIRouter:
    """Create /api/v1 conversation, streaming message, citation, and feedback routes."""
    router = APIRouter(prefix="/api/v1", tags=["conversations"])

    @router.post(
        "/repos/{repo_id}/conversations",
        response_model=ConversationSummary,
        status_code=status.HTTP_201_CREATED,
    )
    def create_conversation_endpoint(
        repo_id: uuid.UUID,
        request: Request,
        response: Response,
        caller: CallerIdentityDep,
        db: DbSessionDep,
        settings: SettingsDep,
    ) -> ConversationSummary:
        summary, new_anon_token = create_repo_conversation(
            db,
            repo_id=repo_id,
            caller=caller,
            anon_session_hours=settings.anon_session_hours,
        )
        db.commit()
        if new_anon_token is not None:
            response.set_cookie(
                key=SESSION_COOKIE_NAME,
                value=new_anon_token,
                max_age=settings.anon_session_hours * 3600,
                httponly=True,
                secure=cookie_secure_flag(settings, request),
                samesite="lax",
                path="/",
            )
        return summary

    @router.get("/repos/{repo_id}/conversations", response_model=ConversationListResponse)
    def list_conversations_endpoint(
        repo_id: uuid.UUID,
        caller: CallerIdentityDep,
        db: DbSessionDep,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: Annotated[str | None, Query()] = None,
    ) -> ConversationListResponse:
        return list_repo_conversations(
            db,
            repo_id=repo_id,
            caller=caller,
            limit=limit,
            cursor=cursor,
        )

    @router.get("/conversations/{conversation_id}", response_model=ConversationDetailResponse)
    def get_conversation_endpoint(
        conversation_id: uuid.UUID,
        caller: CallerIdentityDep,
        db: DbSessionDep,
    ) -> ConversationDetailResponse:
        return get_conversation_detail(db, conversation_id=conversation_id, caller=caller)

    @router.post("/conversations/{conversation_id}/messages")
    def post_message_stream_endpoint(
        conversation_id: uuid.UUID,
        payload: CreateMessageRequest,
        request: Request,
        caller: CallerIdentityDep,
        db: DbSessionDep,
        settings: SettingsDep,
        embedder: EmbeddingClientDep,
        llm: LLMClientDep,
        tracker: ConversationTrackerDep,
    ) -> StreamingResponse:
        client_ip_hash = get_client_ip_hash(request, settings=settings)
        prepared = prepare_question_stream(
            db,
            conversation_id=conversation_id,
            caller=caller,
            payload=payload,
            client_ip_hash=client_ip_hash,
            settings=settings,
            tracker=tracker,
        )
        return StreamingResponse(
            stream_question_sse(
                request=request,
                session_factory=request.app.state.session_factory,
                prepared=prepared,
                embedder=embedder,
                llm=llm,
                settings=settings,
                tracker=tracker,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/citations/{citation_id}", response_model=CitationDetail)
    def get_citation_endpoint(
        citation_id: uuid.UUID,
        caller: CallerIdentityDep,
        db: DbSessionDep,
    ) -> CitationDetail:
        return get_citation_detail_for_caller(db, citation_id=citation_id, caller=caller)

    @router.put("/messages/{message_id}/feedback", response_model=FeedbackResponse)
    def put_feedback_endpoint(
        message_id: uuid.UUID,
        payload: PutFeedbackRequest,
        caller: CallerIdentityDep,
        db: DbSessionDep,
    ) -> FeedbackResponse:
        result = put_message_feedback(db, message_id=message_id, caller=caller, payload=payload)
        db.commit()
        return result

    return router
