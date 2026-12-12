"""Unit tests for retrieval evaluation metrics."""

import uuid

import pytest

from app.models.chunk import Chunk
from app.services.retrieval.assembler import AssembledChunk
from app.services.retrieval.eval_metrics import (
    EvalQuestion,
    QuestionEvalResult,
    evaluate_question_hits,
    summarize_eval,
)


def _assembled_chunk(
    *,
    file_path: str,
    qualified_symbol_name: str,
    symbol_name: str,
    text: str,
) -> AssembledChunk:
    chunk = Chunk(
        id=uuid.uuid4(),
        repo_id=uuid.uuid4(),
        state="published",
        source_type="code",
        chunk_index=0,
        chunking_method="ast",
        text=text,
        content_hash=b"h",
        token_count=4,
        file_path=file_path,
        qualified_symbol_name=qualified_symbol_name,
        symbol_name=symbol_name,
    )
    return AssembledChunk(handle=1, chunk=chunk, score=0.5)


def test_file_hit_when_expected_file_is_retrieved() -> None:
    question = EvalQuestion(
        id="q01",
        question="How does Session.request work?",
        expected_files=("src/requests/sessions.py",),
        expected_symbols=(),
    )
    chunks = [
        _assembled_chunk(
            file_path="src/requests/sessions.py",
            qualified_symbol_name="Session.request",
            symbol_name="request",
            text="def request(): pass",
        )
    ]

    result = evaluate_question_hits(question, chunks)

    assert result.file_hit is True


def test_file_hit_false_when_expected_file_is_not_retrieved() -> None:
    question = EvalQuestion(
        id="q02",
        question="How does Session.request work?",
        expected_files=("src/requests/sessions.py",),
        expected_symbols=(),
    )
    chunks = [
        _assembled_chunk(
            file_path="src/requests/models.py",
            qualified_symbol_name="Response",
            symbol_name="Response",
            text="class Response: pass",
        )
    ]

    result = evaluate_question_hits(question, chunks)

    assert result.file_hit is False


def test_symbol_hit_on_matching_qualified_symbol_name() -> None:
    question = EvalQuestion(
        id="q03",
        question="How does Session.request work?",
        expected_files=(),
        expected_symbols=("Session.request",),
    )
    chunks = [
        _assembled_chunk(
            file_path="src/requests/sessions.py",
            qualified_symbol_name="Session.request",
            symbol_name="request",
            text="def request(): pass",
        )
    ]

    result = evaluate_question_hits(question, chunks)

    assert result.symbol_hit is True


def test_summarize_eval_calculates_exact_hit_rates() -> None:
    results = [
        QuestionEvalResult("q01", True, True, True, [], []),
        QuestionEvalResult("q02", True, False, True, [], []),
        QuestionEvalResult("q03", False, True, True, [], []),
        QuestionEvalResult("q04", False, False, False, [], []),
    ]

    summary = summarize_eval("hybrid", results)

    assert summary.total_questions == 4
    assert summary.file_hit_rate == 2 / 4
    assert summary.symbol_hit_rate == 2 / 4
    assert summary.any_hit_rate == 3 / 4


def test_summarize_eval_raises_value_error_on_empty_input() -> None:
    with pytest.raises(ValueError):
        summarize_eval("hybrid", [])
