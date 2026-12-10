"""Fixture-driven offline fake GitHub provider for tests."""

import io
import tarfile
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import ErrorCode
from app.providers.errors import PermanentProviderError, ProviderError
from app.providers.github.base import RepoMetadata


@dataclass(frozen=True, slots=True)
class FakeRepoFixture:
    """In-memory repository metadata and file tree for FakeGitHubClient."""

    metadata: RepoMetadata
    files: dict[str, bytes]


class FakeGitHubClient:
    """Offline GitHubClient serving fixture metadata and generated .tar.gz archives."""

    def __init__(
        self,
        repos: dict[tuple[str, str], FakeRepoFixture] | None = None,
        *,
        fail_with: ProviderError | None = None,
    ) -> None:
        self._repos: dict[tuple[str, str], FakeRepoFixture] = {
            (owner.lower(), name.lower()): fixture
            for (owner, name), fixture in (repos or {}).items()
        }
        self.fail_with = fail_with

    def get_repo_metadata(self, *, owner: str, name: str) -> RepoMetadata:
        """Return fixture metadata, or raise PermanentProviderError for missing/private repos."""
        if self.fail_with is not None:
            raise self.fail_with
        fixture = self._repos.get((owner.lower(), name.lower()))
        if fixture is None:
            raise PermanentProviderError(
                code=ErrorCode.REPO_NOT_FOUND_ON_GITHUB,
                message=f"Repository {owner}/{name} not found.",
            )
        if fixture.metadata.is_private:
            raise PermanentProviderError(
                code=ErrorCode.REPO_NOT_PUBLIC,
                message=f"Repository {owner}/{name} is private.",
            )
        return fixture.metadata

    def download_archive(
        self,
        *,
        owner: str,
        name: str,
        sha: str,
        dest_path: Path,
    ) -> Path:
        """Write a deterministic .tar.gz archive of the fixture files to dest_path."""
        if self.fail_with is not None:
            raise self.fail_with
        fixture = self._repos.get((owner.lower(), name.lower()))
        if fixture is None:
            raise PermanentProviderError(
                code=ErrorCode.REPO_NOT_FOUND_ON_GITHUB,
                message=f"Repository {owner}/{name} not found.",
            )

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        root_prefix = f"{owner}-{name}-{sha[:7]}"
        with tarfile.open(dest_path, "w:gz") as archive:
            for rel_path, content in sorted(fixture.files.items()):
                clean_rel = rel_path.lstrip("/")
                info = tarfile.TarInfo(name=f"{root_prefix}/{clean_rel}")
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
        return dest_path
