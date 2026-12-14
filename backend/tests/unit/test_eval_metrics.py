"""Unit tests for retrieval evaluation metrics."""

import uuid

import pytest

from app.models.chunk import Chunk
from app.services.retrieval.assembler import AssembledChunk
from app.services.retrieval.eval_metrics import (
    EvalQuestion,
    ExpectedLineSpan,
    QuestionEvalResult,
    evaluate_question_hits,
    summarize_eval,
)


def _assembled_chunk(
    *,
    file_path: str,
    qualified_symbol_name: str | None,
    symbol_name: str | None,
    text: str,
    start_line: int | None = None,
    end_line: int | None = None,
    chunking_method: str = "ast",
) -> AssembledChunk:
    chunk = Chunk(
        id=uuid.uuid4(),
        repo_id=uuid.uuid4(),
        state="published",
        source_type="code",
        chunk_index=0,
        chunking_method=chunking_method,
        text=text,
        content_hash=b"h",
        token_count=4,
        file_path=file_path,
        qualified_symbol_name=qualified_symbol_name,
        symbol_name=symbol_name,
        start_line=start_line,
        end_line=end_line,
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
    assert summary.file_hits == 2
    assert summary.symbol_hits == 2


def test_naive_cpp_chunk_scores_fairly_on_signature_and_line_span() -> None:
    question = EvalQuestion(
        id="cpp-q01",
        question="How does insert_impl handle duplicates?",
        expected_files=("include/tsl/ordered_hash.h",),
        expected_symbols=("tsl::detail_ordered_hash::ordered_hash::insert_impl",),
        expected_spans=(
            ExpectedLineSpan(
                file_path="include/tsl/ordered_hash.h",
                start_line=100,
                end_line=120,
            ),
        ),
    )
    # Naive chunk has no symbol metadata and splits across lines 95-110 (partial overlap, not intact).
    naive_partial = _assembled_chunk(
        file_path="include/tsl/ordered_hash.h",
        qualified_symbol_name=None,
        symbol_name=None,
        chunking_method="naive",
        start_line=95,
        end_line=110,
        text="std::pair<iterator, bool> insert_impl(const K& key) {\n  return {};\n}",
    )
    naive_res = evaluate_question_hits(question, [naive_partial])
    assert naive_res.file_hit is True
    assert naive_res.symbol_hit is True
    assert naive_res.span_overlap_hit is True
    assert naive_res.span_intact_hit is False
    assert naive_res.span_coverage_ratio == pytest.approx(11 / 21, abs=1e-4)

    # Intact chunk covering full 100-120 range satisfies span_intact_hit too.
    ast_intact = _assembled_chunk(
        file_path="include/tsl/ordered_hash.h",
        qualified_symbol_name="tsl::detail_ordered_hash::ordered_hash::insert_impl",
        symbol_name="insert_impl",
        chunking_method="ast",
        start_line=100,
        end_line=120,
        text="std::pair<iterator, bool> insert_impl(const K& key) {}",
    )
    ast_res = evaluate_question_hits(question, [ast_intact])
    assert ast_res.span_overlap_hit is True
    assert ast_res.span_intact_hit is True
    assert ast_res.span_coverage_ratio == 1.0


def test_summarize_eval_raises_value_error_on_empty_input() -> None:
    with pytest.raises(ValueError):
        summarize_eval("hybrid", [])
