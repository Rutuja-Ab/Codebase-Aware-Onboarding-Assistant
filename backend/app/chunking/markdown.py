"""Markdown heading-section chunker (FR-3.6)."""

import re
from dataclasses import dataclass

from app.chunking.base import ChunkRecord, ChunkResult
from app.chunking.fallback import chunk_lines_with_overlap

_ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


@dataclass(slots=True)
class _Section:
    start_line: int
    end_line: int
    lines: list[str]
    symbol_name: str | None
    qualified_symbol_name: str | None
    parent_symbol: str | None


def chunk_markdown(
    *,
    file_path: str,
    content: str,
    max_tokens: int = 512,
) -> ChunkResult:
    """Split Markdown docs into heading sections, preserving hierarchy context."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be positive")
    if not content.strip():
        return ChunkResult()

    lines = content.splitlines()
    sections: list[_Section] = []
    heading_stack: list[tuple[int, str]] = []
    active_fence: str | None = None

    current_start = 1
    current_lines: list[str] = []
    current_symbol: str | None = None
    current_qualified: str | None = None
    current_parent: str | None = None

    for idx, line in enumerate(lines, start=1):
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if active_fence is None:
                active_fence = marker[0]
            elif marker[0] == active_fence:
                active_fence = None

        heading_match = None if active_fence is not None else _ATX_HEADING_RE.match(line)
        if heading_match:
            if any(item.strip() for item in current_lines):
                sections.append(
                    _Section(
                        start_line=current_start,
                        end_line=idx - 1,
                        lines=current_lines,
                        symbol_name=current_symbol,
                        qualified_symbol_name=current_qualified,
                        parent_symbol=current_parent,
                    )
                )

            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            parent_titles = [item[1] for item in heading_stack]
            heading_stack.append((level, title))

            current_start = idx
            current_lines = [line]
            current_symbol = title
            current_parent = " > ".join(parent_titles) if parent_titles else None
            current_qualified = " > ".join(item[1] for item in heading_stack)
        else:
            current_lines.append(line)

    if any(item.strip() for item in current_lines):
        sections.append(
            _Section(
                start_line=current_start,
                end_line=len(lines),
                lines=current_lines,
                symbol_name=current_symbol,
                qualified_symbol_name=current_qualified,
                parent_symbol=current_parent,
            )
        )

    chunks: list[ChunkRecord] = []
    for section in sections:
        header = (
            f"# file: {file_path} | section: {section.qualified_symbol_name}\n"
            if section.qualified_symbol_name
            else f"# file: {file_path}\n"
        )
        section_result = chunk_lines_with_overlap(
            file_path=file_path,
            content="\n".join(section.lines),
            max_tokens=max_tokens,
            overlap_lines=2,
            source_type="doc",
            language="markdown",
            chunking_method="heading",
            start_line_offset=section.start_line - 1,
            start_chunk_index=len(chunks),
            header_override=header,
            symbol_name=section.symbol_name,
            qualified_symbol_name=section.qualified_symbol_name,
            symbol_kind="heading" if section.symbol_name else None,
            parent_symbol=section.parent_symbol,
        )
        chunks.extend(section_result.chunks)

    return ChunkResult(chunks=chunks)
