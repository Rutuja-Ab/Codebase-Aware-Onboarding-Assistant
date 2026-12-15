"""Safe repository archive extraction defending against traversal, links, and bombs."""

import shutil
import tarfile
import time
from pathlib import Path, PurePosixPath

from app.core.errors import ErrorCode, ValidationDomainError

_CHUNK_SIZE = 64 * 1024
_DEFAULT_MAX_ENTRIES = 20_000
_DEFAULT_MAX_FILE_BYTES = 10 * 1024 * 1024
_DEFAULT_MAX_TOTAL_BYTES = 150 * 1024 * 1024
_DEFAULT_MAX_EXTRACT_SECONDS = 30.0
_PAX_HEADER_TYPES = frozenset({tarfile.XGLTYPE, tarfile.XHDTYPE})


def _validate_member_path(raw_name: str, dest_root: Path) -> Path:
    if not raw_name or "\x00" in raw_name or "\\" in raw_name:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive contains an invalid file path.",
        )

    posix_path = PurePosixPath(raw_name)
    if posix_path.is_absolute() or raw_name.startswith("/"):
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive contains an absolute path.",
        )

    parts = [part for part in posix_path.parts if part not in ("", ".")]
    if not parts:
        return dest_root
    if any(part == ".." or ":" in part for part in parts):
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive contains a path traversal entry.",
        )

    resolved_target = (dest_root / Path(*parts)).resolve()
    if resolved_target != dest_root and not resolved_target.is_relative_to(dest_root):
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive entry escapes extraction directory.",
        )
    return resolved_target


def _validate_link_member(
    member: tarfile.TarInfo,
    dest_root: Path,
) -> None:
    """Reject links whose name or target escapes dest_root; benign in-repo links are skipped."""
    target = _validate_member_path(member.name, dest_root)
    raw_link = member.linkname
    if not raw_link or "\x00" in raw_link or "\\" in raw_link:
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive contains an invalid symbolic or hard link target.",
        )

    posix_link = PurePosixPath(raw_link)
    if (
        posix_link.is_absolute()
        or raw_link.startswith("/")
        or any(":" in p for p in posix_link.parts)
    ):
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive contains a link pointing outside extraction directory.",
        )

    base_dir = target.parent if member.issym() else dest_root
    resolved_target = (base_dir / Path(*posix_link.parts)).resolve()
    if resolved_target != dest_root and not resolved_target.is_relative_to(dest_root):
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Archive contains a link escaping extraction directory.",
        )


def safe_extract_tarball(
    archive_path: Path,
    dest_dir: Path,
    *,
    max_entries: int = _DEFAULT_MAX_ENTRIES,
    max_file_bytes: int = _DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int = _DEFAULT_MAX_TOTAL_BYTES,
    max_seconds: float = _DEFAULT_MAX_EXTRACT_SECONDS,
) -> Path:
    """Safely extract a .tar.gz archive into dest_dir and return the repository root.

    Rejects symlinks, hardlinks, special files, path traversal, oversized files/archives,
    and slow extractions (ARCHITECTURE §14).
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_root = dest_dir.resolve()
    started = time.monotonic()
    total_bytes = 0
    entry_count = 0

    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            for member in archive:
                if time.monotonic() - started > max_seconds:
                    raise ValidationDomainError(
                        code=ErrorCode.REPO_TOO_LARGE,
                        message="Archive extraction exceeded time limit.",
                    )

                if member.type in _PAX_HEADER_TYPES:
                    continue

                if member.issym() or member.islnk():
                    _validate_link_member(member, dest_root)
                    # Benign in-repo links are never created on disk to keep extraction link-free.
                    continue

                if not (member.isdir() or member.isreg()):
                    raise ValidationDomainError(
                        code=ErrorCode.VALIDATION_ERROR,
                        message="Archive contains unsupported special file entry.",
                    )

                entry_count += 1
                if entry_count > max_entries:
                    raise ValidationDomainError(
                        code=ErrorCode.REPO_TOO_LARGE,
                        message="Archive exceeds maximum entry count.",
                    )

                target = _validate_member_path(member.name, dest_root)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue

                if member.size < 0 or member.size > max_file_bytes:
                    raise ValidationDomainError(
                        code=ErrorCode.REPO_TOO_LARGE,
                        message="Archive contains a file exceeding the per-file size limit.",
                    )

                extracted_stream = archive.extractfile(member)
                if extracted_stream is None:
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                file_bytes = 0
                with extracted_stream, target.open("wb") as out_file:
                    while True:
                        chunk = extracted_stream.read(_CHUNK_SIZE)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if file_bytes > max_file_bytes or total_bytes > max_total_bytes:
                            raise ValidationDomainError(
                                code=ErrorCode.REPO_TOO_LARGE,
                                message="Extracted archive exceeds maximum size limit.",
                            )
                        out_file.write(chunk)
    except tarfile.TarError as exc:
        shutil.rmtree(dest_root, ignore_errors=True)
        raise ValidationDomainError(
            code=ErrorCode.VALIDATION_ERROR,
            message="Invalid or corrupted repository archive.",
        ) from exc
    except Exception:
        shutil.rmtree(dest_root, ignore_errors=True)
        raise

    # GitHub tarballs wrap all files in a single <owner>-<repo>-<sha>/ directory.
    top_entries = list(dest_root.iterdir())
    if len(top_entries) == 1 and top_entries[0].is_dir():
        return top_entries[0]
    return dest_root
