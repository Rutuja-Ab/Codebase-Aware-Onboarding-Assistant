"""Context deduplication, token-budget packing, handle assignment, and retrieval trace."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.models.chunk import Chunk
from app.services.retrieval.fusion import FusedChunk


@dataclass(frozen=True, slots=True)
class AssembledChunk:
    """Selected chunk paired with its 1-based prompt citation handle [n]."""

    handle: int
    chunk: Chunk
    score: float


@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    """Diagnostic retrieval summary stored on assistant messages (IDs and scores only)."""

    query: str
    intent: str
    vector_candidates: int
    keyword_candidates: int
    symbol_candidates: int
    selected_chunks: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class AssembledContext:
    """Final deduplicated, budget-bounded context ready for answering or evaluation."""

    items: list[AssembledChunk]
    total_tokens: int
    trace: RetrievalTrace


def _overlaps_existing_file_range(
    candidate: Chunk,
    seen_ranges_by_file: dict[str, list[tuple[int, int]]],
) -> bool:
    if (
        candidate.file_path is None
        or candidate.start_line is None
        or candidate.end_line is None
    ):
        return False

    existing = seen_ranges_by_file.get(candidate.file_path, [])
    for start, end in existing:
        if candidate.start_line <= end and candidate.end_line >= start:
            return True
    return False


def assemble_context(
    fused_chunks: Sequence[FusedChunk],
    *,
    query: str,
    intent: str,
    token_budget: int = 6000,
    channel_counts: tuple[int, int, int] = (0, 0, 0),
) -> AssembledContext:
    """Deduplicate overlapping chunks and pack within token_budget with numbered handles."""
    if token_budget <= 0:
        raise ValueError("token_budget must be positive")

    selected: list[AssembledChunk] = []
    seen_ids: set[uuid.UUID] = set()
    seen_ranges_by_file: dict[str, list[tuple[int, int]]] = {}
    total_tokens = 0

    for item in fused_chunks:
        chunk = item.chunk
        if chunk.id in seen_ids:
            continue
        if _overlaps_existing_file_range(chunk, seen_ranges_by_file):
            continue
        if total_tokens + chunk.token_count > token_budget:
            continue

        seen_ids.add(chunk.id)
        if (
            chunk.file_path is not None
            and chunk.start_line is not None
            and chunk.end_line is not None
        ):
            seen_ranges_by_file.setdefault(chunk.file_path, []).append(
                (chunk.start_line, chunk.end_line)
            )

        selected.append(
            AssembledChunk(
                handle=len(selected) + 1,
                chunk=chunk,
                score=item.score,
            )
        )
        total_tokens += chunk.token_count

    trace = RetrievalTrace(
        query=query,
        intent=intent,
        vector_candidates=channel_counts[0],
        keyword_candidates=channel_counts[1],
        symbol_candidates=channel_counts[2],
        selected_chunks=[
            {
                "handle": entry.handle,
                "chunk_id": str(entry.chunk.id),
                "score": round(entry.score, 6),
                "source_type": entry.chunk.source_type,
            }
            for entry in selected
        ],
    )
    return AssembledContext(items=selected, total_tokens=total_tokens, trace=trace)
