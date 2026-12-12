"""Grounded Q&A orchestration service: retrieve -> prompt -> stream/generate -> validate citations."""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, ErrorCode, ValidationDomainError
from app.models.enums import RepoStatus
from app.models.repository import Repository
from app.providers.embeddings.base import EmbeddingClient
from app.providers.errors import ProviderError
from app.providers.llm.base import LLMClient
from app.services.answering.citations import ValidatedCitation, validate_citations
from app.services.answering.prompts import ANSWER_PROMPT_VERSION, build_answer_prompts
from app.services.retrieval.assembler import RetrievalTrace
from app.services.retrieval.fusion import DEFAULT_RRF_K
from app.services.retrieval.service import retrieve_context


class AnswerStatus(StrEnum):
    """Lifecycle outcome of a generated assistant answer (DATABASE §3.8)."""

    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True, slots=True)
class AnswerResult:
    """Grounded answer with validated citations and diagnostic metadata."""

    status: str
    text: str
    citations: list[ValidatedCitation]
    dropped_handles: list[int]
    partially_unsupported: bool
    insufficient_evidence: bool
    prompt_version: str
    model: str | None
    latency_ms: int
    retrieval_trace: RetrievalTrace
    error_code: str | None = None


def answer_question(
    session: Session,
    *,
    repo: Repository,
    question: str,
    embedder: EmbeddingClient,
    llm: LLMClient,
    model_name: str | None = None,
    stream: bool = True,
    on_token: Callable[[str], None] | None = None,
    top_k_vector: int = 20,
    top_k_keyword: int = 20,
    top_k_symbol: int = 20,
    context_token_budget: int = 6000,
    rrf_k: int = DEFAULT_RRF_K,
    source_types: Sequence[str] | None = None,
    path_prefix: str | None = None,
) -> AnswerResult:
    """Retrieve context for question, stream or generate grounded answer, and validate citations."""
    cleaned_question = question.strip()
    if not cleaned_question:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Question must not be empty.",
        )

    if repo.status != RepoStatus.READY.value or not repo.indexed_sha:
        raise ConflictError(
            code=ErrorCode.REPO_NOT_READY,
            message="Repository must finish indexing before answering questions.",
        )

    started = time.monotonic()
    context = retrieve_context(
        session,
        repo_id=repo.id,
        query=cleaned_question,
        embedder=embedder,
        top_k_vector=top_k_vector,
        top_k_keyword=top_k_keyword,
        top_k_symbol=top_k_symbol,
        context_token_budget=context_token_budget,
        rrf_k=rrf_k,
        source_types=source_types,
        path_prefix=path_prefix,
    )

    system_prompt, user_prompt = build_answer_prompts(cleaned_question, context)

    status = AnswerStatus.COMPLETE.value
    error_code: str | None = None
    resolved_model = model_name or getattr(llm, "model_name", None) or getattr(llm, "model", None)

    if stream:
        parts: list[str] = []
        try:
            for piece in llm.stream(system_prompt=system_prompt, user_prompt=user_prompt):
                parts.append(piece)
                if on_token is not None:
                    on_token(piece)
        except ProviderError as exc:
            if not parts:
                raise
            status = AnswerStatus.INCOMPLETE.value
            error_code = exc.code.value
        raw_text = "".join(parts)
    else:
        response = llm.generate(system_prompt=system_prompt, user_prompt=user_prompt)
        raw_text = response.text
        resolved_model = response.model or resolved_model
        if on_token is not None and raw_text:
            on_token(raw_text)

    validated = validate_citations(
        raw_text,
        context,
        repo_owner=repo.github_owner,
        repo_name=repo.github_name,
        indexed_sha=repo.indexed_sha,
    )
    latency_ms = max(0, int((time.monotonic() - started) * 1000))

    return AnswerResult(
        status=status,
        text=validated.text,
        citations=validated.citations,
        dropped_handles=validated.dropped_handles,
        partially_unsupported=validated.partially_unsupported,
        insufficient_evidence=validated.insufficient_evidence,
        prompt_version=ANSWER_PROMPT_VERSION,
        model=str(resolved_model) if resolved_model else None,
        latency_ms=latency_ms,
        retrieval_trace=context.trace,
        error_code=error_code,
    )
