"""Validate answer citations against the assembled retrieval context."""

import re
from dataclasses import dataclass
from urllib.parse import quote
from uuid import UUID

from app.services.retrieval.assembler import AssembledContext

_MAX_CITATION_SNIPPET_CHARS = 50000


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
    commit_sha: str | None = None
    issue_number: int | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class ValidatedAnswer:
    text: str
    citations: list[ValidatedCitation]
    dropped_handles: list[int]
    partially_unsupported: bool
    insufficient_evidence: bool


def build_github_url(
    *,
    repo_owner: str | None,
    repo_name: str | None,
    indexed_sha: str | None,
    source_type: str,
    file_path: str | None,
    start_line: int | None,
    end_line: int | None,
    commit_sha: str | None = None,
    issue_number: int | None = None,
) -> str | None:
    """Construct canonical server-side GitHub permalink for any chunk or citation source."""
    if not repo_owner or not repo_name:
        return None
    base = f"https://github.com/{repo_owner}/{repo_name}"

    if source_type == "commit" and commit_sha:
        return f"{base}/commit/{commit_sha}"
    if source_type == "issue" and issue_number is not None:
        return f"{base}/issues/{issue_number}"
    if source_type == "pr" and issue_number is not None:
        return f"{base}/pull/{issue_number}"
    if indexed_sha and file_path:
        encoded_path = quote(file_path, safe="/")
        url = f"{base}/blob/{indexed_sha}/{encoded_path}"
        if start_line is not None and end_line is not None:
            url += f"#L{start_line}-L{end_line}"
        return url
    return None


def build_citation_label(
    *,
    source_type: str,
    file_path: str | None,
    start_line: int | None,
    end_line: int | None,
    symbol_name: str | None = None,
    commit_sha: str | None = None,
    issue_number: int | None = None,
) -> str:
    """Format a compact human-readable citation badge label."""
    if source_type in ("code", "doc") and file_path:
        base = (
            f"{file_path}:{start_line}-{end_line}"
            if start_line is not None and end_line is not None
            else file_path
        )
        return f"{base} ({symbol_name})" if symbol_name else base
    if source_type == "commit" and commit_sha:
        return f"commit {commit_sha[:7]}"
    if source_type == "issue" and issue_number is not None:
        return f"issue #{issue_number}"
    if source_type == "pr" and issue_number is not None:
        return f"PR #{issue_number}"
    return file_path or source_type


def build_provisional_citations(
    assembled_context: AssembledContext,
    *,
    repo_owner: str | None = None,
    repo_name: str | None = None,
    indexed_sha: str | None = None,
) -> list[dict[str, object]]:
    """Build provisional Citation summary dicts for retrieved chunks before token generation."""
    items: list[dict[str, object]] = []
    for entry in assembled_context.items:
        chunk = getattr(entry, "chunk", entry)
        symbol_name = chunk.qualified_symbol_name or chunk.symbol_name
        commit_sha = getattr(chunk, "commit_sha", None)
        issue_number = getattr(chunk, "issue_number", None)
        label = build_citation_label(
            source_type=chunk.source_type,
            file_path=chunk.file_path,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
            symbol_name=symbol_name,
            commit_sha=commit_sha,
            issue_number=issue_number,
        )
        github_url = build_github_url(
            repo_owner=repo_owner,
            repo_name=repo_name,
            indexed_sha=indexed_sha,
            source_type=chunk.source_type,
            file_path=chunk.file_path,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
            commit_sha=commit_sha,
            issue_number=issue_number,
        )
        items.append(
            {
                "id": None,
                "ordinal": entry.handle,
                "label": label,
                "source_type": chunk.source_type,
                "file_path": chunk.file_path,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
                "commit_sha": commit_sha,
                "issue_number": issue_number,
                "github_url": github_url,
            }
        )
    return items


def validate_citations(
    answer_text: str,
    assembled_context: AssembledContext,
    *,
    repo_owner: str | None = None,
    repo_name: str | None = None,
    indexed_sha: str | None = None,
) -> ValidatedAnswer:
    """Keep only citations whose handles exist in the assembled context."""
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
    dropped_handles = sorted(set(found_handles) - set(chunks_by_handle))

    citations: list[ValidatedCitation] = []
    for handle in valid_handles:
        chunk = chunks_by_handle[handle]
        file_path = chunk.file_path
        start_line = chunk.start_line
        end_line = chunk.end_line
        symbol_name = chunk.qualified_symbol_name or chunk.symbol_name
        commit_sha = getattr(chunk, "commit_sha", None)
        issue_number = getattr(chunk, "issue_number", None)

        github_url = build_github_url(
            repo_owner=repo_owner,
            repo_name=repo_name,
            indexed_sha=indexed_sha,
            source_type=chunk.source_type,
            file_path=file_path,
            start_line=start_line,
            end_line=end_line,
            commit_sha=commit_sha,
            issue_number=issue_number,
        )
        label = build_citation_label(
            source_type=chunk.source_type,
            file_path=file_path,
            start_line=start_line,
            end_line=end_line,
            symbol_name=symbol_name,
            commit_sha=commit_sha,
            issue_number=issue_number,
        )
        citations.append(
            ValidatedCitation(
                handle=handle,
                chunk_id=chunk.id,
                source_type=chunk.source_type,
                file_path=file_path,
                start_line=start_line,
                end_line=end_line,
                symbol_name=symbol_name,
                snippet=chunk.text.strip()[:_MAX_CITATION_SNIPPET_CHARS],
                github_url=github_url,
                commit_sha=commit_sha,
                issue_number=issue_number,
                label=label,
            )
        )

    cleaned_text = re.sub(
        r"\[(\d+)\]",
        lambda match: (
            ""
            if int(match.group(1)) in dropped_handles
            else match.group(0)
        ),
        answer_text,
    )

    insufficient_evidence = "insufficient evidence" in answer_text.lower()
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
