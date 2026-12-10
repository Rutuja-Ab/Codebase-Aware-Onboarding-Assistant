"""Naive fixed-size chunker used solely as the Phase 8 evaluation baseline (FR-10.2)."""

from app.chunking.base import (
    CHARS_PER_TOKEN_ESTIMATE,
    ChunkRecord,
    ChunkResult,
    make_chunk_record,
)

DEFAULT_NAIVE_OVERLAP_CHARS = 80


def chunk_naive_fixed(
    *,
    file_path: str,
    content: str,
    max_tokens: int = 512,
    overlap_chars: int = DEFAULT_NAIVE_OVERLAP_CHARS,
    source_type: str = "code",
    language: str | None = None,
) -> ChunkResult:
    """Slice content into fixed-size character windows ignoring syntactic boundaries."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if overlap_chars < 0:
        raise ValueError("overlap_chars must be non-negative")
    if not content.strip():
        return ChunkResult()

    window_chars = max(CHARS_PER_TOKEN_ESTIMATE, max_tokens * CHARS_PER_TOKEN_ESTIMATE)
    step = max(1, window_chars - min(overlap_chars, window_chars - 1))

    chunks: list[ChunkRecord] = []
    start = 0
    chunk_index = 0
    total_len = len(content)

    while start < total_len:
        end = min(total_len, start + window_chars)
        window_text = content[start:end]
        if window_text.strip():
            start_line = content.count("\n", 0, start) + 1
            end_line = start_line + window_text.count("\n")
            chunks.append(
                make_chunk_record(
                    source_type=source_type,
                    chunk_index=chunk_index,
                    chunking_method="naive",
                    text=window_text,
                    file_path=file_path,
                    start_line=start_line,
                    end_line=end_line,
                    language=language,
                )
            )
            chunk_index += 1

        if end >= total_len:
            break
        start += step

    return ChunkResult(chunks=chunks)
