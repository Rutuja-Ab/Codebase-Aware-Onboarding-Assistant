
"""Evaluation metrics for retrieval strategies."""

from dataclasses import dataclass
from collections.abc import Sequence
import re

# Adjust this import if AssembledChunk is defined in another module.
from app.services.retrieval.assembler import AssembledChunk


@dataclass
class EvalQuestion:
    id: str
    question: str
    expected_files: tuple[str, ...]
    expected_symbols: tuple[str, ...]


@dataclass
class QuestionEvalResult:
    question_id: str
    file_hit: bool
    symbol_hit: bool
    any_hit: bool
    retrieved_files: list[str]
    retrieved_symbols: list[str]


@dataclass
class StrategyEvalSummary:
    strategy: str
    total_questions: int
    file_hit_rate: float
    symbol_hit_rate: float
    any_hit_rate: float
    results: list[QuestionEvalResult]


def _contains_symbol_definition(
    symbol: str,
    chunk_text: str,
) -> bool:
    """Check whether an AST chunk contains a symbol definition."""

    name = symbol.split(".")[-1]

    pattern = rf"\b(?:async\s+)?def\s+{re.escape(name)}\b|\bclass\s+{re.escape(name)}\b"

    return re.search(pattern, chunk_text) is not None


def evaluate_question_hits(
    question: EvalQuestion,
    retrieved_chunks: Sequence[AssembledChunk],
) -> QuestionEvalResult:
    """Evaluate file and symbol hits for one question."""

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

    # Check whether any expected file was retrieved.
    file_hit = any(
        expected_file in retrieved_files
        for expected_file in question.expected_files
    )

    # Check symbol metadata first, then inspect chunk definitions.
    symbol_hit = any(
        expected_symbol in retrieved_symbols
        or any(
            _contains_symbol_definition(expected_symbol, item.chunk.text)
            for item in retrieved_chunks
        )
        for expected_symbol in question.expected_symbols
    )

    return QuestionEvalResult(
        question_id=question.id,
        file_hit=file_hit,
        symbol_hit=symbol_hit,
        any_hit=file_hit or symbol_hit,
        retrieved_files=retrieved_files,
        retrieved_symbols=retrieved_symbols,
    )


def summarize_eval(
    strategy: str,
    results: Sequence[QuestionEvalResult],
) -> StrategyEvalSummary:
    """Calculate retrieval hit rates for a strategy."""

    if not results:
        raise ValueError("Cannot summarize evaluation with no results")

    total = len(results)

    file_hit_rate = sum(r.file_hit for r in results) / total
    symbol_hit_rate = sum(r.symbol_hit for r in results) / total
    any_hit_rate = sum(r.any_hit for r in results) / total

    return StrategyEvalSummary(
        strategy=strategy,
        total_questions=total,
        file_hit_rate=file_hit_rate,
        symbol_hit_rate=symbol_hit_rate,
        any_hit_rate=any_hit_rate,
        results=list(results),
    )
