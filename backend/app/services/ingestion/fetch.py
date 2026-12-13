"""Lean fetch-stage orchestration: metadata check, temp archive download, safe extract, filter."""

import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import ErrorCode, ValidationDomainError
from app.providers.github.base import GitHubClient, RepoMetadata
from app.services.ingestion.archive import safe_extract_tarball
from app.services.ingestion.file_filter import SourceFile, collect_source_files

# GitHub size_kb includes git history/assets, so reject early only at a generous multiplier.
_EARLY_METADATA_SIZE_MULTIPLIER = 4


@dataclass(frozen=True, slots=True)
class FetchedRepository:
    """In-memory result of the fetch stage after temporary files are deleted."""

    metadata: RepoMetadata
    files: list[SourceFile]


def fetch_validated_metadata(
    github: GitHubClient,
    *,
    owner: str,
    name: str,
    max_source_mb: int = 50,
) -> RepoMetadata:
    """Fetch GitHub metadata and verify public visibility and early size cap."""
    metadata = github.get_repo_metadata(owner=owner, name=name)
    if metadata.is_private:
        raise ValidationDomainError(
            code=ErrorCode.REPO_NOT_PUBLIC,
            message=f"Repository {owner}/{name} is private.",
        )

    max_metadata_kb = max_source_mb * 1024 * _EARLY_METADATA_SIZE_MULTIPLIER
    if metadata.size_kb > max_metadata_kb:
        raise ValidationDomainError(
            code=ErrorCode.REPO_TOO_LARGE,
            message=f"Repository {owner}/{name} exceeds size cap before download.",
        )
    return metadata


def fetch_repository_files(
    github: GitHubClient,
    *,
    owner: str,
    name: str,
    max_source_files: int = 2000,
    max_source_mb: int = 50,
    temp_parent_dir: Path | None = None,
    metadata: RepoMetadata | None = None,
) -> FetchedRepository:
    """Fetch metadata, download archive at head SHA, safely extract, filter, and clean up."""
    resolved_metadata = metadata or fetch_validated_metadata(
        github,
        owner=owner,
        name=name,
        max_source_mb=max_source_mb,
    )

    with tempfile.TemporaryDirectory(prefix="rag_fetch_", dir=temp_parent_dir) as tmp_root:
        tmp_path = Path(tmp_root)
        archive_path = tmp_path / "repo.tar.gz"
        extract_dir = tmp_path / "extracted"

        github.download_archive(
            owner=resolved_metadata.owner,
            name=resolved_metadata.name,
            sha=resolved_metadata.head_sha,
            dest_path=archive_path,
        )
        repo_root = safe_extract_tarball(archive_path, extract_dir)
        files = collect_source_files(
            repo_root,
            max_source_files=max_source_files,
            max_source_mb=max_source_mb,
        )

    return FetchedRepository(metadata=resolved_metadata, files=files)
