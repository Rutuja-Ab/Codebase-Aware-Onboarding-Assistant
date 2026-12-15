"""Unit tests for grounded answering service with FakeLLMClient."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.core.errors import ConflictError, ErrorCode
from app.models.enums import RepoStatus
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import TransientProviderError
from app.providers.llm.fake import FakeLLMClient
from app.services.answering import service as answering_service
from app.services.answering.prompts import ANSWER_PROMPT_VERSION
from app.services.retrieval.assembler import AssembledChunk, AssembledContext, RetrievalTrace


def _fake_repo(
    *, status: str = RepoStatus.READY.value, sha: str | None = "a" * 40
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        github_owner="psf",
        github_name="requests",
        status=status,
        indexed_sha=sha,
    )


def _fake_context() -> AssembledContext:
    chunk = SimpleNamespace(
        id=uuid4(),
        source_type="code",
        file_path="src/requests/sessions.py",
        start_line=10,
        end_line=22,
        qualified_symbol_name="Session.request",
        symbol_name="request",
        commit_sha=None,
        issue_number=None,
        text="def request(self, method, url):\n    return self.send(prep)",
    )
    return AssembledContext(
        items=[AssembledChunk(handle=1, chunk=chunk, score=0.95)],  # type: ignore[arg-type]
        total_tokens=16,
        trace=RetrievalTrace(
            query="How does Session.request work?",
            intent="STRUCTURE",
            vector_candidates=1,
            keyword_candidates=1,
            symbol_candidates=1,
            selected_chunks=[{"chunk_id": str(chunk.id), "handle": 1, "score": 0.95}],
        ),
    )


def test_answer_question_streams_validates_citations_and_records_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        answering_service,
        "retrieve_context",
        lambda *_args, **_kwargs: _fake_context(),
    )
    llm = FakeLLMClient(
        scripted_reply="Session.request prepares and sends requests [1] and drops [99].",
        chunk_size=12,
    )
    streamed_tokens: list[str] = []

    result = answering_service.answer_question(
        None,  # type: ignore[arg-type]
        repo=_fake_repo(),  # type: ignore[arg-type]
        question="How does Session.request work?",
        embedder=FakeEmbeddingClient(),
        llm=llm,
        stream=True,
        on_token=streamed_tokens.append,
    )

    assert len(streamed_tokens) > 1
    assert result.status == "complete"
    assert result.prompt_version == ANSWER_PROMPT_VERSION
    assert result.dropped_handles == [99]
    assert result.partially_unsupported is True
    assert len(result.citations) == 1
    assert result.citations[0].file_path == "src/requests/sessions.py"
    assert "[99]" not in result.text


def test_answer_question_marks_mid_stream_failure_as_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        answering_service,
        "retrieve_context",
        lambda *_args, **_kwargs: _fake_context(),
    )
    llm = FakeLLMClient(
        scripted_reply="Session.request sends HTTP traffic via [1].",
        chunk_size=10,
        fail_after_chunks=2,
        fail_with=TransientProviderError(
            code=ErrorCode.LLM_UNAVAILABLE,
            message="Simulated stream drop",
        ),
    )

    result = answering_service.answer_question(
        None,  # type: ignore[arg-type]
        repo=_fake_repo(),  # type: ignore[arg-type]
        question="How does Session.request work?",
        embedder=FakeEmbeddingClient(),
        llm=llm,
        stream=True,
    )

    assert result.status == "incomplete"
    assert result.error_code == ErrorCode.LLM_UNAVAILABLE.value
    assert result.text == "Session.request send"


def test_answer_question_rejects_unindexed_repository() -> None:
    with pytest.raises(ConflictError) as exc_info:
        answering_service.answer_question(
            None,  # type: ignore[arg-type]
            repo=_fake_repo(status=RepoStatus.QUEUED.value, sha=None),  # type: ignore[arg-type]
            question="How does Session work?",
            embedder=FakeEmbeddingClient(),
            llm=FakeLLMClient(),
        )
    assert exc_info.value.code == ErrorCode.REPO_NOT_READY
