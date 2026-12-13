"""Strict GitHub repository URL parser to prevent SSRF (FR-2.1, AGENTS §10.2)."""

import re
from urllib.parse import urlparse

from app.core.errors import ErrorCode, ValidationDomainError

_ALLOWED_URL_HOSTS = frozenset({"github.com", "www.github.com"})
_GITHUB_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")


def parse_github_repo_url(
    raw_url: str,
    *,
    allow_shorthand: bool = False,
) -> tuple[str, str]:
    """Parse a public GitHub repository URL into validated (owner, name).

    When allow_shorthand=True, also accepts 'owner/repo' without a URL scheme (API §7.1).
    Never returns a URL to fetch directly; callers must construct allowlisted API URLs.
    Raises ValidationDomainError(REPO_URL_INVALID) on malformed or non-GitHub URLs.
    """
    cleaned = raw_url.strip()
    if not cleaned:
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Repository URL must not be empty.",
        )

    if (
        allow_shorthand
        and "://" not in cleaned
        and ":" not in cleaned
        and "?" not in cleaned
        and "#" not in cleaned
        and "@" not in cleaned
        and "\\" not in cleaned
    ):
        parts = [seg for seg in cleaned.split("/") if seg]
        if len(parts) == 2 and not cleaned.startswith("/"):
            cleaned = f"https://github.com/{parts[0]}/{parts[1]}"

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"https", "http"}:
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Repository URL must use http or https.",
        )
    if parsed.username or parsed.password or parsed.port is not None:
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Repository URL must not include credentials or a custom port.",
        )
    if (parsed.hostname or "").lower() not in _ALLOWED_URL_HOSTS:
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Only github.com repository URLs are supported.",
        )
    if parsed.query or parsed.fragment or parsed.params:
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Repository URL must not contain query parameters or fragments.",
        )

    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) != 2:
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Repository URL must be in the form https://github.com/<owner>/<repo>.",
        )

    owner, repo = segments
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not _GITHUB_OWNER_RE.match(owner):
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Invalid GitHub owner name.",
        )
    if repo in {"", ".", ".."} or not _GITHUB_REPO_RE.match(repo):
        raise ValidationDomainError(
            code=ErrorCode.REPO_URL_INVALID,
            message="Invalid GitHub repository name.",
        )

    return owner, repo
