"""Real GitHub REST client enforcing host allowlists, rate limits, and archive size caps."""

import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from app.core.errors import ErrorCode
from app.providers.errors import PermanentProviderError, TransientProviderError
from app.providers.github.base import RepoMetadata

_API_HOST = "api.github.com"
_ALLOWED_GITHUB_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
    }
)
_MAX_REDIRECTS = 3
_DEFAULT_MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
_SHA_40_HEX_RE = re.compile(r"^[0-9a-f]{40}$")


def _compute_retry_after(headers: httpx.Headers) -> int:
    raw_retry_after = headers.get("Retry-After")
    if raw_retry_after and raw_retry_after.isdigit():
        return max(1, int(raw_retry_after))

    raw_reset = headers.get("X-RateLimit-Reset")
    if raw_reset and raw_reset.isdigit():
        return max(1, int(raw_reset) - int(time.time()))

    return 60


def _validate_allowlisted_https_url(url: str) -> str:
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or hostname not in _ALLOWED_GITHUB_HOSTS:
        raise PermanentProviderError(
            code=ErrorCode.GITHUB_UNAVAILABLE,
            message="Blocked request or redirect to non-allowlisted host.",
        )
    return url


def _raise_for_github_status(response: httpx.Response, *, owner: str, name: str) -> None:
    status = response.status_code
    if 200 <= status < 300:
        return

    if status == 404:
        raise PermanentProviderError(
            code=ErrorCode.REPO_NOT_FOUND_ON_GITHUB,
            message=f"Repository {owner}/{name} was not found on GitHub.",
        )
    if status == 401:
        raise PermanentProviderError(
            code=ErrorCode.GITHUB_UNAVAILABLE,
            message="GitHub authentication failed.",
        )
    if status == 429 or (
        status == 403
        and (
            response.headers.get("X-RateLimit-Remaining") == "0"
            or "Retry-After" in response.headers
        )
    ):
        raise TransientProviderError(
            code=ErrorCode.GITHUB_RATE_LIMITED,
            message="GitHub API rate limit exceeded.",
            retry_after=_compute_retry_after(response.headers),
        )
    if status == 403:
        raise PermanentProviderError(
            code=ErrorCode.REPO_NOT_PUBLIC,
            message=f"Repository {owner}/{name} is not publicly accessible.",
        )
    if status >= 500:
        raise TransientProviderError(
            code=ErrorCode.GITHUB_UNAVAILABLE,
            message=f"GitHub upstream error (HTTP {status}).",
        )
    raise PermanentProviderError(
        code=ErrorCode.GITHUB_UNAVAILABLE,
        message=f"Unexpected GitHub response (HTTP {status}).",
    )


class HttpGitHubClient:
    """GitHubClient backed by httpx with strict allowlisted hosts and streaming caps."""

    def __init__(
        self,
        *,
        token: str | None = None,
        api_version: str = "2022-11-28",
        timeout_seconds: float = 30.0,
        max_archive_bytes: int = _DEFAULT_MAX_ARCHIVE_BYTES,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token = token.strip() if token else None
        self._api_version = api_version
        self._max_archive_bytes = max_archive_bytes
        self._client = httpx.Client(
            timeout=timeout_seconds,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        self._client.close()

    def _build_headers(self, url: str) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": self._api_version,
            "User-Agent": "codebase-onboarding-assistant/0.1",
        }
        host = (urlparse(url).hostname or "").lower()
        if self._token and host == _API_HOST:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _get_json(self, url: str, *, owner: str, name: str) -> dict[str, object]:
        _validate_allowlisted_https_url(url)
        try:
            response = self._client.get(url, headers=self._build_headers(url))
        except httpx.TimeoutException as exc:
            raise TransientProviderError(
                code=ErrorCode.UPSTREAM_TIMEOUT,
                message="GitHub request timed out.",
            ) from exc
        except httpx.RequestError as exc:
            raise TransientProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="Failed to reach GitHub API.",
            ) from exc

        _raise_for_github_status(response, owner=owner, name=name)
        data = response.json()
        if not isinstance(data, dict):
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="Invalid JSON response from GitHub.",
            )
        return data

    def get_repo_metadata(self, *, owner: str, name: str) -> RepoMetadata:
        """Fetch public repository metadata and default branch head SHA."""
        repo_url = f"https://{_API_HOST}/repos/{owner}/{name}"
        repo_data = self._get_json(repo_url, owner=owner, name=name)

        is_private = bool(repo_data.get("private", False))
        if is_private:
            raise PermanentProviderError(
                code=ErrorCode.REPO_NOT_PUBLIC,
                message=f"Repository {owner}/{name} is private.",
            )

        default_branch = str(repo_data.get("default_branch") or "")
        raw_size = repo_data.get("size")
        size_kb = raw_size if isinstance(raw_size, int) and not isinstance(raw_size, bool) else 0
        if not default_branch:
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub metadata missing default_branch.",
            )

        commit_url = f"https://{_API_HOST}/repos/{owner}/{name}/commits/{default_branch}"
        commit_data = self._get_json(commit_url, owner=owner, name=name)
        head_sha = str(commit_data.get("sha") or "").lower()
        if not _SHA_40_HEX_RE.match(head_sha):
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub metadata returned an invalid commit SHA.",
            )

        raw_owner = repo_data.get("owner")
        owner_login = (
            str(raw_owner.get("login", owner))
            if isinstance(raw_owner, dict)
            else owner
        )
        return RepoMetadata(
            owner=owner_login,
            name=str(repo_data.get("name") or name),
            default_branch=default_branch,
            is_private=False,
            size_kb=size_kb,
            head_sha=head_sha,
        )

    def download_archive(
        self,
        *,
        owner: str,
        name: str,
        sha: str,
        dest_path: Path,
    ) -> Path:
        """Stream repository tarball at pinned sha to dest_path, enforcing host & byte limits."""
        current_url = f"https://{_API_HOST}/repos/{owner}/{name}/tarball/{sha}"
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        for _ in range(_MAX_REDIRECTS + 1):
            _validate_allowlisted_https_url(current_url)
            try:
                with self._client.stream(
                    "GET",
                    current_url,
                    headers=self._build_headers(current_url),
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("Location")
                        if not location:
                            raise PermanentProviderError(
                                code=ErrorCode.GITHUB_UNAVAILABLE,
                                message="GitHub redirect missing Location header.",
                            )
                        current_url = _validate_allowlisted_https_url(
                            urljoin(current_url, location)
                        )
                        continue

                    _raise_for_github_status(response, owner=owner, name=name)

                    total_bytes = 0
                    with dest_path.open("wb") as out_file:
                        for chunk in response.iter_bytes():
                            total_bytes += len(chunk)
                            if total_bytes > self._max_archive_bytes:
                                raise PermanentProviderError(
                                    code=ErrorCode.REPO_TOO_LARGE,
                                    message="Downloaded repository archive exceeds size limit.",
                                )
                            out_file.write(chunk)
                    return dest_path
            except httpx.TimeoutException as exc:
                raise TransientProviderError(
                    code=ErrorCode.UPSTREAM_TIMEOUT,
                    message="GitHub archive download timed out.",
                ) from exc
            except httpx.RequestError as exc:
                raise TransientProviderError(
                    code=ErrorCode.GITHUB_UNAVAILABLE,
                    message="Network error while downloading GitHub archive.",
                ) from exc

        raise PermanentProviderError(
            code=ErrorCode.GITHUB_UNAVAILABLE,
            message="Too many redirects while downloading GitHub archive.",
        )
