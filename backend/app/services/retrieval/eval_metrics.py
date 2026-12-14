"""Evaluation metrics for retrieval strategies."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.services.retrieval.assembler import AssembledChunk


@dataclass(frozen=True, slots=True)
class ExpectedLineSpan:
    """Strategy-agnostic ground-truth file + inclusive line span for an answer target."""

    file_path: str
    start_line: int
    end_line: int


@dataclass
class EvalQuestion:
    id: str
    question: str
    expected_files: tuple[str, ...]
    expected_symbols: tuple[str, ...]
    expected_spans: tuple[ExpectedLineSpan, ...] = ()


@dataclass
class QuestionEvalResult:
    question_id: str
    file_hit: bool
    symbol_hit: bool
    any_hit: bool
    retrieved_files: list[str]
    retrieved_symbols: list[str]
    span_overlap_hit: bool = False
    span_intact_hit: bool = False
    span_coverage_ratio: float = 0.0


@dataclass
class StrategyEvalSummary:
    strategy: str
    total_questions: int
    file_hit_rate: float
    symbol_hit_rate: float
    any_hit_rate: float
    results: list[QuestionEvalResult]
    span_overlap_hit_rate: float = 0.0
    span_intact_hit_rate: float = 0.0
    mean_span_coverage: float = 0.0
    file_hits: int = 0
    symbol_hits: int = 0
    span_overlap_hits: int = 0
    span_intact_hits: int = 0


def _contains_symbol_definition(
    symbol: str,
    chunk_text: str,
) -> bool:
    """Check whether chunk text defines or declares a Python or C++ symbol."""
    name = symbol.rsplit("::", 1)[-1].rsplit(".", 1)[-1]
    escaped = re.escape(name)
    pattern = (
        rf"\b(?:async\s+)?def\s+{escaped}\b"
        rf"|\b(?:class|struct|enum(?:\s+class)?|namespace)\s+{escaped}\b"
        rf"|(?<!\.)(?<!->)\b~?{escaped}\s*\("
    )
    return re.search(pattern, chunk_text) is not None


def _evaluate_span_metrics(
    spans: Sequence[ExpectedLineSpan],
    retrieved_chunks: Sequence[AssembledChunk],
) -> tuple[bool, bool, float]:
    """Compute strategy-agnostic line-range overlap, full intact containment, and line coverage."""
    if not spans:
        return False, False, 0.0

    total_lines = 0
    covered_total = 0
    intact_hit = False

    for span in spans:
        span_len = max(1, span.end_line - span.start_line + 1)
        total_lines += span_len
        covered: set[int] = set()
        for item in retrieved_chunks:
            chunk = item.chunk
            if chunk.file_path != span.file_path:
                continue
            if chunk.start_line is None or chunk.end_line is None:
                continue
            overlap_start = max(chunk.start_line, span.start_line)
            overlap_end = min(chunk.end_line, span.end_line)
            if overlap_start <= overlap_end:
                covered.update(range(overlap_start, overlap_end + 1))
                if chunk.start_line <= span.start_line and chunk.end_line >= span.end_line:
                    intact_hit = True
        covered_total += len(covered)

    overlap_hit = covered_total > 0
    coverage_ratio = round(covered_total / total_lines, 4) if total_lines > 0 else 0.0
    return overlap_hit, intact_hit, coverage_ratio


def evaluate_question_hits(
    question: EvalQuestion,
    retrieved_chunks: Sequence[AssembledChunk],
) -> QuestionEvalResult:
    """Evaluate file, symbol, and strategy-agnostic line-span hits for one question."""
    retrieved_files = list(
        dict.fromkeys(
            item.chunk.file_path
            for item in retrieved_chunks
            if item.chunk.file_path
        )
    )

    retrieved_symbols = list(
        dict.fromkeys(
            symbol
            for item in retrieved_chunks
            for symbol in (
                item.chunk.qualified_symbol_name,
                item.chunk.symbol_name,
            )
            if symbol
        )
    )

    file_hit = any(
        expected_file in retrieved_files
        for expected_file in question.expected_files
    )

    candidate_chunks = (
        [
            item
            for item in retrieved_chunks
            if not question.expected_files or item.chunk.file_path in question.expected_files
        ]
    )
    symbol_hit = any(
        expected_symbol in retrieved_symbols
        or any(
            _contains_symbol_definition(expected_symbol, item.chunk.text)
            for item in candidate_chunks
        )
        for expected_symbol in question.expected_symbols
    )

    span_overlap_hit, span_intact_hit, span_coverage_ratio = _evaluate_span_metrics(
        question.expected_spans,
        retrieved_chunks,
    )

    return QuestionEvalResult(
        question_id=question.id,
        file_hit=file_hit,
        symbol_hit=symbol_hit,
        any_hit=file_hit or symbol_hit or span_overlap_hit,
        retrieved_files=retrieved_files,
        retrieved_symbols=retrieved_symbols,
        span_overlap_hit=span_overlap_hit,
        span_intact_hit=span_intact_hit,
        span_coverage_ratio=span_coverage_ratio,
    )


def summarize_eval(
    strategy: str,
    results: Sequence[QuestionEvalResult],
) -> StrategyEvalSummary:
    """Calculate retrieval hit counts and rates for a strategy."""
    if not results:
        raise ValueError("Cannot summarize evaluation with no results")

    total = len(results)
    file_hits = sum(1 for r in results if r.file_hit)
    symbol_hits = sum(1 for r in results if r.symbol_hit)
    span_overlap_hits = sum(1 for r in results if r.span_overlap_hit)
    span_intact_hits = sum(1 for r in results if r.span_intact_hit)
    mean_span_coverage = round(sum(r.span_coverage_ratio for r in results) / total, 4)

    return StrategyEvalSummary(
        strategy=strategy,
        total_questions=total,
        file_hit_rate=file_hits / total,
        symbol_hit_rate=symbol_hits / total,
        any_hit_rate=sum(1 for r in results if r.any_hit) / total,
        results=list(results),
        span_overlap_hit_rate=span_overlap_hits / total,
        span_intact_hit_rate=span_intact_hits / total,
        mean_span_coverage=mean_span_coverage,
        file_hits=file_hits,
        symbol_hits=symbol_hits,
        span_overlap_hits=span_overlap_hits,
        span_intact_hits=span_intact_hits,
    )
