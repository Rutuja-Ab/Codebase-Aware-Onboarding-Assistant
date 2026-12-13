"""Unit tests for GitHub URL parsing, HttpGitHubClient, file filtering, and fetch cleanup."""

import io
import tarfile
from pathlib import Path

import httpx
import pytest

from app.core.errors import ErrorCode, ValidationDomainError
from app.providers.errors import PermanentProviderError, TransientProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.github.http import HttpGitHubClient
from app.services.ingestion.fetch import fetch_repository_files
from app.services.ingestion.file_filter import collect_source_files
from app.services.ingestion.github_url import parse_github_repo_url


def _make_tarball_bytes(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.mark.parametrize(
    ("raw_url", "expected"),
    [
        ("https://github.com/psf/requests", ("psf", "requests")),
        ("https://github.com/psf/requests/", ("psf", "requests")),
        ("https://github.com/psf/requests.git", ("psf", "requests")),
        ("https://www.github.com/my-org/my_repo.v2", ("my-org", "my_repo.v2")),
    ],
)
def test_parse_github_repo_url_valid(raw_url: str, expected: tuple[str, str]) -> None:
    assert parse_github_repo_url(raw_url) == expected


def test_http_github_client_metadata_and_redirect_download(tmp_path: Path) -> None:
    sha = "a" * 40
    tar_bytes = _make_tarball_bytes({"psf-requests-aaaaaaa/src/api.py": b"def get(): pass\n"})

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://api.github.com/repos/psf/requests":
            assert request.headers["Authorization"] == "Bearer fake-token"
            return httpx.Response(
                200,
                json={
                    "private": False,
                    "default_branch": "main",
                    "size": 120,
                    "owner": {"login": "psf"},
                    "name": "requests",
                },
            )
        if url == "https://api.github.com/repos/psf/requests/commits/main":
            return httpx.Response(200, json={"sha": sha})
        if url == f"https://api.github.com/repos/psf/requests/tarball/{sha}":
            return httpx.Response(
                302,
                headers={"Location": f"https://codeload.github.com/psf/requests/tar.gz/{sha}"},
            )
        if url == f"https://codeload.github.com/psf/requests/tar.gz/{sha}":
            # Token must not be forwarded to redirect targets off api.github.com.
            assert "Authorization" not in request.headers
            return httpx.Response(200, content=tar_bytes)
        return httpx.Response(404)

    client = HttpGitHubClient(token="fake-token", transport=httpx.MockTransport(handler))
    try:
        meta = client.get_repo_metadata(owner="psf", name="requests")
        assert meta.head_sha == sha
        assert meta.default_branch == "main"

        out = client.download_archive(
            owner="psf",
            name="requests",
            sha=sha,
            dest_path=tmp_path / "repo.tar.gz",
        )
        assert out.read_bytes() == tar_bytes
    finally:
        client.close()


def test_http_github_client_rate_limit_and_error_mapping() -> None:
    def rate_limit_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "42"},
            json={"message": "rate limit exceeded"},
        )

    limited = HttpGitHubClient(transport=httpx.MockTransport(rate_limit_handler))
    try:
        with pytest.raises(TransientProviderError) as exc_info:
            limited.get_repo_metadata(owner="psf", name="requests")
        assert exc_info.value.code == ErrorCode.GITHUB_RATE_LIMITED
        assert exc_info.value.retry_after == 42
        assert exc_info.value.is_transient is True
    finally:
        limited.close()

    unauth = HttpGitHubClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(401))
    )
    try:
        with pytest.raises(PermanentProviderError) as auth_exc:
            unauth.get_repo_metadata(owner="psf", name="requests")
        assert auth_exc.value.code == ErrorCode.GITHUB_UNAVAILABLE
        assert auth_exc.value.is_transient is False
    finally:
        unauth.close()


def test_file_filter_drops_dependencies_lockfiles_minified_and_binaries(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Doc\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "pkg.js").write_text("module.exports = {}\n", encoding="utf-8")
    (tmp_path / "test" / "3rdparty" / "doctest").mkdir(parents=True)
    (tmp_path / "test" / "3rdparty" / "doctest" / "doctest.h").write_text(
        "#define DOCTEST 1\n", encoding="utf-8"
    )
    (tmp_path / "external").mkdir()
    (tmp_path / "external" / "vendored.h").write_text("int vendored();\n", encoding="utf-8")
    (tmp_path / "package-lock.json").write_text("{}", encoding="utf-8")
    (tmp_path / "app.min.js").write_text("var a=1;", encoding="utf-8")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "blob.txt").write_bytes(b"abc\x00def")

    kept = collect_source_files(tmp_path)
    assert [item.path for item in kept] == ["README.md", "src/main.py"]


def test_file_filter_enforces_file_count_and_mb_caps(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("y = 2\n", encoding="utf-8")

    with pytest.raises(ValidationDomainError) as count_exc:
        collect_source_files(tmp_path, max_source_files=1)
    assert count_exc.value.code == ErrorCode.REPO_TOO_LARGE

    (tmp_path / "big.py").write_text("a" * (1024 * 1024 + 10), encoding="utf-8")
    with pytest.raises(ValidationDomainError) as size_exc:
        collect_source_files(tmp_path, max_source_files=10, max_source_mb=1)
    assert size_exc.value.code == ErrorCode.REPO_TOO_LARGE


def test_fetch_repository_files_cleans_temp_dir_on_success_and_failure(tmp_path: Path) -> None:
    sha = "c" * 40
    github = FakeGitHubClient(
        {
            ("psf", "requests"): FakeRepoFixture(
                metadata=RepoMetadata(
                    owner="psf",
                    name="requests",
                    default_branch="main",
                    is_private=False,
                    size_kb=20,
                    head_sha=sha,
                ),
                files={"src/app.py": b"def run(): return 1\n", "uv.lock": b"lock"},
            )
        }
    )

    fetched = fetch_repository_files(
        github,
        owner="psf",
        name="requests",
        temp_parent_dir=tmp_path,
    )
    assert [f.path for f in fetched.files] == ["src/app.py"]
    assert list(tmp_path.iterdir()) == []

    with pytest.raises(ValidationDomainError):
        fetch_repository_files(
            github,
            owner="psf",
            name="requests",
            max_source_files=0,
            temp_parent_dir=tmp_path,
        )
    assert list(tmp_path.iterdir()) == []
