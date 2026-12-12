"""Security tests for SSRF URL/redirect guards and malicious archive rejection (ARCHITECTURE §14)."""

import io
import tarfile
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from app.core.errors import ErrorCode, ValidationDomainError
from app.providers.errors import PermanentProviderError
from app.providers.github.http import HttpGitHubClient
from app.services.ingestion.archive import safe_extract_tarball
from app.services.ingestion.github_url import parse_github_repo_url


def _write_custom_tar(path: Path, builder: Callable[[tarfile.TarFile], None]) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        builder(tar)
    return path


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://169.254.169.254/latest/meta-data",
        "https://evil.com/psf/requests",
        "https://github.com.evil.com/psf/requests",
        "https://user:pass@github.com/psf/requests",
        "https://github.com:8443/psf/requests",
        "https://github.com/psf/requests?token=secret",
        "https://github.com/psf/requests/tree/main",
        "file:///etc/passwd",
        "https://github.com/../etc/passwd",
    ],
)
def test_rejects_ssrf_and_malformed_github_urls(bad_url: str) -> None:
    with pytest.raises(ValidationDomainError) as exc_info:
        parse_github_repo_url(bad_url)
    assert exc_info.value.code == ErrorCode.REPO_URL_INVALID


def test_http_client_blocks_redirect_to_non_github_host(tmp_path: Path) -> None:
    def redirect_to_metadata(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data"},
        )

    client = HttpGitHubClient(transport=httpx.MockTransport(redirect_to_metadata))
    try:
        with pytest.raises(PermanentProviderError) as exc_info:
            client.download_archive(
                owner="psf",
                name="requests",
                sha="a" * 40,
                dest_path=tmp_path / "repo.tar.gz",
            )
        assert exc_info.value.code == ErrorCode.GITHUB_UNAVAILABLE
    finally:
        client.close()


@pytest.mark.parametrize(
    "malicious_name",
    [
        "../escape.py",
        "repo/../../escape.py",
        "/etc/passwd",
        "C:\\Windows\\system.ini",
        "repo\\..\\escape.py",
    ],
)
def test_archive_rejects_path_traversal_and_absolute_paths(
    tmp_path: Path, malicious_name: str
) -> None:
    def _build(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name=malicious_name)
        data = b"pwned"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    arc = _write_custom_tar(tmp_path / "traversal.tar.gz", _build)
    with pytest.raises(ValidationDomainError) as exc_info:
        safe_extract_tarball(arc, tmp_path / "out")
    assert exc_info.value.code == ErrorCode.VALIDATION_ERROR


def test_archive_rejects_symlinks_and_hardlinks(tmp_path: Path) -> None:
    def _build_abs_symlink(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="repo/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)

    arc = _write_custom_tar(tmp_path / "symlink.tar.gz", _build_abs_symlink)
    with pytest.raises(ValidationDomainError) as exc_info:
        safe_extract_tarball(arc, tmp_path / "out_sym")
    assert exc_info.value.code == ErrorCode.VALIDATION_ERROR

    def _build_escaping_rel_symlink(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="repo/sub/link")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../../etc/passwd"
        tar.addfile(info)

    rel_arc = _write_custom_tar(tmp_path / "rel_symlink.tar.gz", _build_escaping_rel_symlink)
    with pytest.raises(ValidationDomainError) as rel_exc:
        safe_extract_tarball(rel_arc, tmp_path / "out_rel_sym")
    assert rel_exc.value.code == ErrorCode.VALIDATION_ERROR

    def _build_internal_symlink(tar: tarfile.TarFile) -> None:
        readme = tarfile.TarInfo(name="repo/README.md")
        readme_data = b"# Hello\n"
        readme.size = len(readme_data)
        tar.addfile(readme, io.BytesIO(readme_data))

        link = tarfile.TarInfo(name="repo/docs/README.md")
        link.type = tarfile.SYMTYPE
        link.linkname = "../README.md"
        tar.addfile(link)

    ok_arc = _write_custom_tar(tmp_path / "internal_sym.tar.gz", _build_internal_symlink)
    root = safe_extract_tarball(ok_arc, tmp_path / "out_ok_sym")
    assert (root / "README.md").is_file()
    assert not (root / "docs" / "README.md").exists()


def test_archive_rejects_oversized_bomb_and_too_many_entries(tmp_path: Path) -> None:
    def _build_bomb(tar: tarfile.TarFile) -> None:
        info = tarfile.TarInfo(name="repo/big.txt")
        data = b"A" * 2048
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    bomb = _write_custom_tar(tmp_path / "bomb.tar.gz", _build_bomb)
    with pytest.raises(ValidationDomainError) as exc_info:
        safe_extract_tarball(bomb, tmp_path / "out_bomb", max_total_bytes=1024)
    assert exc_info.value.code == ErrorCode.REPO_TOO_LARGE

    def _build_many(tar: tarfile.TarFile) -> None:
        for i in range(5):
            info = tarfile.TarInfo(name=f"repo/f{i}.py")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))

    many = _write_custom_tar(tmp_path / "many.tar.gz", _build_many)
    with pytest.raises(ValidationDomainError) as count_exc:
        safe_extract_tarball(many, tmp_path / "out_many", max_entries=3)
    assert count_exc.value.code == ErrorCode.REPO_TOO_LARGE
