"""Validate answer citations against the assembled retrieval context."""

import re
from dataclasses import dataclass
from urllib.parse import quote
from uuid import UUID

from app.services.retrieval.assembler import AssembledContext


@dataclass(frozen=True, slots=True)
class ValidatedCitation:
    handle: int
    chunk_id: UUID
    source_type: str
    file_path: str | None
    start_line: int | None
    end_line: int | None
    symbol_name: str | None
    snippet: str
    github_url: str | None


@dataclass(frozen=True, slots=True)
class ValidatedAnswer:
    text: str
    citations: list[ValidatedCitation]
    dropped_handles: list[int]
    partially_unsupported: bool
    insufficient_evidence: bool


def validate_citations(
    answer_text: str,
    assembled_context: AssembledContext,
    *,
    repo_owner: str | None = None,
    repo_name: str | None = None,
    indexed_sha: str | None = None,
) -> ValidatedAnswer:
    """Keep only citations whose handles exist in the assembled context."""

    # Build a lookup: citation handle -> retrieved chunk.
    chunks_by_handle = {}

    for item in assembled_context.items:
        handle = item.handle
        chunk = getattr(item, "chunk", item)
        chunks_by_handle[handle] = chunk

    found_handles = [
        int(match)
        for match in re.findall(r"\[(\d+)\]", answer_text)
    ]

    valid_handles = list(
        dict.fromkeys(
            handle
            for handle in found_handles
            if handle in chunks_by_handle
        )
    )

    dropped_handles = sorted(
        set(found_handles) - set(chunks_by_handle)
    )

    citations = []

    for handle in valid_handles:
        chunk = chunks_by_handle[handle]

        file_path = chunk.file_path
        start_line = chunk.start_line
        end_line = chunk.end_line

        github_url = None

        if (
            repo_owner
            and repo_name
            and indexed_sha
            and file_path
        ):
            encoded_path = quote(file_path, safe="/")
            github_url = (
                f"https://github.com/{repo_owner}/{repo_name}"
                f"/blob/{indexed_sha}/{encoded_path}"
            )

            if start_line is not None and end_line is not None:
                github_url += f"#L{start_line}-L{end_line}"

        citations.append(
            ValidatedCitation(
                handle=handle,
                chunk_id=chunk.id,
                source_type=chunk.source_type,
                file_path=file_path,
                start_line=start_line,
                end_line=end_line,
                symbol_name=(
                    chunk.qualified_symbol_name or chunk.symbol_name
                ),
                snippet=chunk.text.strip()[:240],
                github_url=github_url,
            )
        )

    # Remove invalid citation markers from the displayed answer.
    cleaned_text = re.sub(
        r"\[(\d+)\]",
        lambda match: (
            ""
            if int(match.group(1)) in dropped_handles
            else match.group(0)
        ),
        answer_text,
    )

    insufficient_evidence = (
        "insufficient evidence" in answer_text.lower()
    )

    partially_unsupported = (
        bool(dropped_handles)
        or (not insufficient_evidence and not citations)
    )

    return ValidatedAnswer(
        text=cleaned_text,
        citations=citations,
        dropped_handles=dropped_handles,
        partially_unsupported=partially_unsupported,
        insufficient_evidence=insufficient_evidence,
    )
