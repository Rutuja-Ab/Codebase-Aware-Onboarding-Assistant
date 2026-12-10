"""Language chunker registry and parse-failure fallback dispatch (FR-3.5, FR-3.8)."""

from collections.abc import Callable
from pathlib import PurePosixPath

from app.chunking.base import ChunkParseError, ChunkResult, ChunkWarning
from app.chunking.fallback import chunk_lines_with_overlap
from app.chunking.markdown import chunk_markdown
from app.chunking.naive import chunk_naive_fixed
from app.chunking.python import chunk_python

PythonChunkerFn = Callable[..., ChunkResult]

_EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".md": "markdown",
    ".markdown": "markdown",
    ".js": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".jsx": "jsx",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".sh": "shell",
}


def infer_language(file_path: str) -> str | None:
    """Infer a language identifier from the file extension."""
    suffix = PurePosixPath(file_path).suffix.lower()
    return _EXTENSION_TO_LANGUAGE.get(suffix)


def chunk_file(
    *,
    file_path: str,
    content: str,
    strategy: str = "ast",
    max_tokens: int = 512,
    python_chunker: PythonChunkerFn = chunk_python,
) -> ChunkResult:
    """Chunk one file according to strategy ('ast' or 'naive') and file extension.

    Parse errors from AST chunkers fall back to the line-aware chunker with a recorded
    ChunkWarning (FR-3.5).
    """
    if strategy not in {"ast", "naive"}:
        raise ValueError(f"Unsupported chunking strategy: {strategy}")

    suffix = PurePosixPath(file_path).suffix.lower()
    language = infer_language(file_path)
    source_type = "doc" if suffix in {".md", ".markdown"} else "code"

    if strategy == "naive":
        return chunk_naive_fixed(
            file_path=file_path,
            content=content,
            max_tokens=max_tokens,
            source_type=source_type,
            language=language,
        )

    if suffix == ".py":
        try:
            return python_chunker(
                file_path=file_path,
                content=content,
                max_tokens=max_tokens,
            )
        except ChunkParseError as exc:
            fallback = chunk_lines_with_overlap(
                file_path=file_path,
                content=content,
                max_tokens=max_tokens,
                source_type="code",
                language="python",
                chunking_method="fallback",
            )
            warning = ChunkWarning(path=file_path, reason=str(exc) or "Python parse failure")
            return ChunkResult(chunks=fallback.chunks, warnings=[warning])

    if suffix in {".md", ".markdown"}:
        return chunk_markdown(
            file_path=file_path,
            content=content,
            max_tokens=max_tokens,
        )

    return chunk_lines_with_overlap(
        file_path=file_path,
        content=content,
        max_tokens=max_tokens,
        source_type=source_type,
        language=language,
        chunking_method="fallback",
    )
