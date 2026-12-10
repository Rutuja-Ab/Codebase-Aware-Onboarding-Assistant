"""Line-aware fallback text chunker with overlap (FR-3.5)."""

from app.chunking.base import (
    CHARS_PER_TOKEN_ESTIMATE,
    ChunkRecord,
    ChunkResult,
    estimate_tokens,
    make_chunk_record,
)

DEFAULT_OVERLAP_LINES = 3


def chunk_lines_with_overlap(
    *,
    file_path: str,
    content: str,
    max_tokens: int = 512,
    overlap_lines: int = DEFAULT_OVERLAP_LINES,
    source_type: str = "code",
    language: str | None = None,
    chunking_method: str = "fallback",
    start_line_offset: int = 0,
    start_chunk_index: int = 0,
    header_override: str | None = None,
    symbol_name: str | None = None,
    qualified_symbol_name: str | None = None,
    symbol_kind: str | None = None,
    parent_symbol: str | None = None,
) -> ChunkResult:
    """Split content along line boundaries with configurable overlap and file context header."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if overlap_lines < 0:
        raise ValueError("overlap_lines must be non-negative")
    if not content.strip():
        return ChunkResult()

    lines = content.splitlines()
    header = header_override if header_override is not None else f"# file: {file_path}\n"
    header_tokens = estimate_tokens(header)
    body_token_budget = max(1, max_tokens - header_tokens)
    max_body_chars = max(CHARS_PER_TOKEN_ESTIMATE, body_token_budget * CHARS_PER_TOKEN_ESTIMATE)

    chunks: list[ChunkRecord] = []
    start_idx = 0
    chunk_index = start_chunk_index

    while start_idx < len(lines):
        # Handle a single oversized line (e.g., long data literal) without exceeding max_tokens.
        if len(lines[start_idx]) > max_body_chars:
            long_line = lines[start_idx]
            line_num = start_line_offset + start_idx + 1
            for offset in range(0, len(long_line), max_body_chars):
                piece = long_line[offset : offset + max_body_chars]
                chunks.append(
                    make_chunk_record(
                        source_type=source_type,
                        chunk_index=chunk_index,
                        chunking_method=chunking_method,
                        text=f"{header}{piece}",
                        file_path=file_path,
                        start_line=line_num,
                        end_line=line_num,
                        language=language,
                        symbol_name=symbol_name,
                        qualified_symbol_name=qualified_symbol_name,
                        symbol_kind=symbol_kind,
                        parent_symbol=parent_symbol,
                    )
                )
                chunk_index += 1
            start_idx += 1
            continue

        end_idx = start_idx
        current_chars = 0
        while end_idx < len(lines):
            line_len = len(lines[end_idx]) + (1 if end_idx > start_idx else 0)
            if end_idx > start_idx and current_chars + line_len > max_body_chars:
                break
            current_chars += line_len
            end_idx += 1

        body = "\n".join(lines[start_idx:end_idx])
        chunks.append(
            make_chunk_record(
                source_type=source_type,
                chunk_index=chunk_index,
                chunking_method=chunking_method,
                text=f"{header}{body}",
                file_path=file_path,
                start_line=start_line_offset + start_idx + 1,
                end_line=start_line_offset + end_idx,
                language=language,
                symbol_name=symbol_name,
                qualified_symbol_name=qualified_symbol_name,
                symbol_kind=symbol_kind,
                parent_symbol=parent_symbol,
            )
        )
        chunk_index += 1

        if end_idx >= len(lines):
            break
        next_start = max(start_idx + 1, end_idx - overlap_lines)
        start_idx = next_start

    return ChunkResult(chunks=chunks)
