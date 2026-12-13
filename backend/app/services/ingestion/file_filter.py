"""Repository file filtering and size-cap enforcement (FR-2.2, FR-2.6, D7)."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from app.core.errors import ErrorCode, ValidationDomainError

_BYTES_PER_MB = 1024 * 1024

IGNORED_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        "dist",
        "build",
        "target",
        "out",
        "coverage",
        "vendor",
        "third_party",
        "thirdparty",
        "third-party",
        "3rdparty",
        "external",
        "deps",
        ".next",
        ".nuxt",
    }
)

IGNORED_LOCKFILES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pipfile.lock",
        "uv.lock",
        "cargo.lock",
        "go.sum",
        "composer.lock",
        "gemfile.lock",
    }
)

IGNORED_BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".a",
        ".o",
        ".obj",
        ".pyc",
        ".pyo",
        ".whl",
        ".jar",
        ".class",
        ".wasm",
        ".ttf",
        ".otf",
        ".woff",
        ".woff2",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".sqlite",
        ".db",
        ".bin",
        ".dat",
    }
)

_MINIFIED_SUFFIXES = (".min.js", ".min.css", ".bundle.js", ".js.map", ".css.map")


@dataclass(frozen=True, slots=True)
class SourceFile:
    """Filtered, UTF-8 decoded repository file ready for chunking."""

    path: str
    content: str
    size_bytes: int


def is_ignored_path(rel_posix: str) -> bool:
    """Return True if rel_posix matches ignored dependencies, build output, lockfiles, or binaries."""
    pure = PurePosixPath(rel_posix)
    lowered_parts = [part.lower() for part in pure.parts]
    if any(part in IGNORED_DIR_NAMES for part in lowered_parts[:-1]):
        return True

    filename = lowered_parts[-1] if lowered_parts else ""
    if not filename:
        return True
    if filename in IGNORED_LOCKFILES:
        return True
    if filename.endswith(_MINIFIED_SUFFIXES):
        return True
    if pure.suffix.lower() in IGNORED_BINARY_EXTENSIONS:
        return True
    return False


def collect_source_files(
    root_dir: Path,
    *,
    max_source_files: int = 2000,
    max_source_mb: int = 50,
) -> list[SourceFile]:
    """Walk root_dir, drop non-useful/binary files, and enforce file count and MB caps."""
    max_total_bytes = max_source_mb * _BYTES_PER_MB
    collected: list[SourceFile] = []
    total_bytes = 0

    candidates = sorted(
        (p for p in root_dir.rglob("*") if p.is_file() and not p.is_symlink()),
        key=lambda p: p.relative_to(root_dir).as_posix(),
    )

    for file_path in candidates:
        rel_posix = file_path.relative_to(root_dir).as_posix()
        if is_ignored_path(rel_posix):
            continue

        raw_bytes = file_path.read_bytes()
        if b"\x00" in raw_bytes:
            continue
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            continue

        size_bytes = len(raw_bytes)
        total_bytes += size_bytes
        if len(collected) + 1 > max_source_files:
            raise ValidationDomainError(
                code=ErrorCode.REPO_TOO_LARGE,
                message=f"Repository exceeds {max_source_files} source files cap.",
            )
        if total_bytes > max_total_bytes:
            raise ValidationDomainError(
                code=ErrorCode.REPO_TOO_LARGE,
                message=f"Repository exceeds {max_source_mb} MB source cap.",
            )

        collected.append(SourceFile(path=rel_posix, content=text, size_bytes=size_bytes))

    return collected
