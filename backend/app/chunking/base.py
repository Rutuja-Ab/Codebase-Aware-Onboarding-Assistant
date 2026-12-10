"""Pure chunking data contracts, token estimation, and content hashing (FR-3.2, FR-3.8).

This module is strictly pure and MUST NOT import from db, models, providers, or api.
"""

import hashlib
from dataclasses import dataclass, field
from typing import Protocol

MAX_CHUNK_TEXT_CHARS = 50_000
CHARS_PER_TOKEN_ESTIMATE = 4


class ChunkParseError(Exception):
    """Raised when an AST parser fails or times out so callers fall back cleanly."""


@dataclass(frozen=True, slots=True)
class ChunkWarning:
    """Recorded parse fallback warning surfaced on the indexing job (FR-3.5)."""

    path: str
    reason: str


@dataclass(frozen=True, slots=True)
class ChunkRecord:
    """Pure output chunk carrying all metadata required by FR-3.2 and DATABASE §3.6."""

    source_type: str
    chunk_index: int
    chunking_method: str
    text: str
    content_hash: bytes
    token_count: int
    file_path: str
    language: str | None
    symbol_name: str | None
    qualified_symbol_name: str | None
    symbol_kind: str | None
    parent_symbol: str | None
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class ChunkResult:
    """Chunks and non-blocking fallback warnings produced for one file."""

    chunks: list[ChunkRecord] = field(default_factory=list)
    warnings: list[ChunkWarning] = field(default_factory=list)


class Chunker(Protocol):
    """Common interface implemented by every language/format chunker (FR-3.8)."""

    def chunk(self, *, file_path: str, content: str, max_tokens: int) -> ChunkResult:
        """Split content from file_path into ordered chunks within max_tokens."""
        ...


def estimate_tokens(text: str) -> int:
    """Return a positive deterministic token estimate (~4 chars per token)."""
    if not text:
        return 1
    return max(1, (len(text) + CHARS_PER_TOKEN_ESTIMATE - 1) // CHARS_PER_TOKEN_ESTIMATE)


def compute_content_hash(
    text: str,
    *,
    source_type: str,
    file_path: str,
    chunking_method: str,
    qualified_symbol_name: str | None = None,
) -> bytes:
    """Compute a stable SHA-256 hash over chunk text and identifying metadata."""
    hasher = hashlib.sha256()
    parts = (
        source_type,
        chunking_method,
        file_path,
        qualified_symbol_name or "",
        text,
    )
    for part in parts:
        encoded = part.encode("utf-8")
        hasher.update(len(encoded).to_bytes(4, "big"))
        hasher.update(encoded)
    return hasher.digest()


def make_chunk_record(
    *,
    source_type: str,
    chunk_index: int,
    chunking_method: str,
    text: str,
    file_path: str,
    start_line: int,
    end_line: int,
    language: str | None = None,
    symbol_name: str | None = None,
    qualified_symbol_name: str | None = None,
    symbol_kind: str | None = None,
    parent_symbol: str | None = None,
) -> ChunkRecord:
    """Construct a validated ChunkRecord with computed token_count and content_hash."""
    if len(text) > MAX_CHUNK_TEXT_CHARS:
        raise ValueError(
            f"Chunk text length {len(text)} exceeds {MAX_CHUNK_TEXT_CHARS} chars ({file_path})."
        )
    if start_line < 1 or end_line < start_line:
        raise ValueError(f"Invalid line range {start_line}..{end_line} for {file_path}.")

    return ChunkRecord(
        source_type=source_type,
        chunk_index=chunk_index,
        chunking_method=chunking_method,
        text=text,
        content_hash=compute_content_hash(
            text,
            source_type=source_type,
            file_path=file_path,
            chunking_method=chunking_method,
            qualified_symbol_name=qualified_symbol_name,
        ),
        token_count=estimate_tokens(text),
        file_path=file_path,
        language=language,
        symbol_name=symbol_name,
        qualified_symbol_name=qualified_symbol_name,
        symbol_kind=symbol_kind,
        parent_symbol=parent_symbol,
        start_line=start_line,
        end_line=end_line,
    )
