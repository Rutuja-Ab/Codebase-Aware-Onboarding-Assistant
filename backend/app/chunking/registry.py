"""Language chunker registry and parse-failure fallback dispatch (FR-3.5, FR-3.8, FR-3.14)."""

from collections.abc import Callable, Sequence
from pathlib import PurePosixPath

from app.chunking.base import ChunkParseError, ChunkResult, ChunkWarning
from app.chunking.cpp import chunk_cpp
from app.chunking.fallback import chunk_lines_with_overlap
from app.chunking.markdown import chunk_markdown
from app.chunking.naive import chunk_naive_fixed
from app.chunking.python import chunk_python

LanguageChunkerFn = Callable[..., ChunkResult]

DEFAULT_CPP_EXTENSIONS: tuple[str, ...] = (".h", ".hpp", ".cpp", ".cc", ".cxx")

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


def normalize_cpp_extensions(cpp_extensions: Sequence[str] | None) -> frozenset[str]:
    """Normalize configured C++ extensions to lowercase dot-prefixed suffixes."""
    source = cpp_extensions if cpp_extensions is not None else DEFAULT_CPP_EXTENSIONS
    normalized: set[str] = set()
    for raw in source:
        cleaned = raw.strip().lower()
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        normalized.add(cleaned)
    return frozenset(normalized)


def infer_language(
    file_path: str,
    *,
    cpp_extensions: Sequence[str] | None = None,
) -> str | None:
    """Infer a language identifier from the file extension."""
    suffix = PurePosixPath(file_path).suffix.lower()
    if suffix in normalize_cpp_extensions(cpp_extensions):
        return "cpp"
    return _EXTENSION_TO_LANGUAGE.get(suffix)


def chunk_file(
    *,
    file_path: str,
    content: str,
    strategy: str = "ast",
    max_tokens: int = 512,
    python_chunker: LanguageChunkerFn = chunk_python,
    cpp_chunker: LanguageChunkerFn = chunk_cpp,
    cpp_extensions: Sequence[str] | None = None,
) -> ChunkResult:
    """Chunk one file according to strategy ('ast' or 'naive') and file extension.

    Parse errors from AST chunkers fall back to the line-aware chunker with a recorded
    ChunkWarning (FR-3.5).
    """
    if strategy not in {"ast", "naive"}:
        raise ValueError(f"Unsupported chunking strategy: {strategy}")

    suffix = PurePosixPath(file_path).suffix.lower()
    normalized_cpp = normalize_cpp_extensions(cpp_extensions)
    language = infer_language(file_path, cpp_extensions=cpp_extensions)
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

    if suffix in normalized_cpp:
        try:
            return cpp_chunker(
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
                language="cpp",
                chunking_method="fallback",
            )
            warning = ChunkWarning(path=file_path, reason=str(exc) or "C++ parse failure")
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
