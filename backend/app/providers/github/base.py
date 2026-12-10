"""GitHub provider interface (NFR-17, API §10.1)."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class RepoMetadata:
    """Public repository metadata fetched before indexing."""

    owner: str
    name: str
    default_branch: str
    is_private: bool
    size_kb: int
    head_sha: str


class GitHubClient(Protocol):
    """Abstract interface for GitHub repository metadata and archive retrieval."""

    def get_repo_metadata(self, *, owner: str, name: str) -> RepoMetadata:
        """Fetch repository visibility, size, default branch, and head commit SHA."""
        ...

    def download_archive(
        self,
        *,
        owner: str,
        name: str,
        sha: str,
        dest_path: Path,
    ) -> Path:
        """Download a repository archive pinned at sha to dest_path and return its path."""
        ...
