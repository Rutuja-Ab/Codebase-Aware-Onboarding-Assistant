"""GitHub OAuth authorization-code client interface, HTTP client, and offline fake."""

from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlencode

import httpx

from app.core.errors import ErrorCode
from app.providers.errors import PermanentProviderError, ProviderError, TransientProviderError

_GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
_GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
_GITHUB_USER_URL = "https://api.github.com/user"


@dataclass(frozen=True, slots=True)
class OAuthUserProfile:
    """Minimal public GitHub profile returned from OAuth login (no email)."""

    github_id: int
    username: str
    avatar_url: str | None = None


@dataclass(frozen=True, slots=True)
class OAuthExchangeResult:
    """Server-to-server OAuth token exchange + user profile result."""

    access_token: str
    profile: OAuthUserProfile


class GitHubOAuthClient(Protocol):
    """Abstract interface for GitHub OAuth sign-in flow (API §6.1-6.2)."""

    def build_authorize_url(self, *, state: str) -> str:
        """Build the GitHub authorization redirect URL including client_id and state."""
        ...

    def exchange_code(self, *, code: str) -> OAuthExchangeResult:
        """Exchange the OAuth callback code for an access token and public user profile."""
        ...


class FakeGitHubOAuthClient:
    """Offline fake OAuth client for security and integration tests."""

    def __init__(
        self,
        *,
        client_id: str = "fake-client-id",
        redirect_url: str = "http://localhost:8000/api/v1/auth/github/callback",
        access_token: str = "gho_fake_oauth_token",
        profile: OAuthUserProfile | None = None,
        fail_with: ProviderError | None = None,
    ) -> None:
        self._client_id = client_id
        self._redirect_url = redirect_url
        self._access_token = access_token
        self._profile = profile or OAuthUserProfile(
            github_id=1001,
            username="fake-octocat",
            avatar_url="https://avatars.githubusercontent.com/u/1001",
        )
        self._fail_with = fail_with
        self.exchanged_codes: list[str] = []

    def build_authorize_url(self, *, state: str) -> str:
        params = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": self._redirect_url,
                "state": state,
                "scope": "",
                "prompt": "select_account",
            }
        )
        return f"{_GITHUB_AUTHORIZE_URL}?{params}"

    def exchange_code(self, *, code: str) -> OAuthExchangeResult:
        self.exchanged_codes.append(code)
        if self._fail_with is not None:
            raise self._fail_with
        return OAuthExchangeResult(access_token=self._access_token, profile=self._profile)


class HttpGitHubOAuthClient:
    """Real GitHub OAuth client exchanging codes server-to-server over HTTPS."""

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_url: str,
        api_version: str = "2022-11-28",
        timeout_seconds: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_url = redirect_url
        self._api_version = api_version
        self._client = httpx.Client(timeout=timeout_seconds, transport=transport)

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def build_authorize_url(self, *, state: str) -> str:
        params = urlencode(
            {
                "client_id": self._client_id,
                "redirect_uri": self._redirect_url,
                "state": state,
                "prompt": "select_account",
            }
        )
        return f"{_GITHUB_AUTHORIZE_URL}?{params}"

    def exchange_code(self, *, code: str) -> OAuthExchangeResult:
        if not code or not code.strip():
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="Missing OAuth authorization code.",
            )

        try:
            token_resp = self._client.post(
                _GITHUB_TOKEN_URL,
                headers={"Accept": "application/json"},
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "code": code.strip(),
                    "redirect_uri": self._redirect_url,
                },
            )
        except httpx.TimeoutException as exc:
            raise TransientProviderError(
                code=ErrorCode.UPSTREAM_TIMEOUT,
                message="GitHub OAuth token request timed out.",
            ) from exc
        except httpx.RequestError as exc:
            raise TransientProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="Network error exchanging GitHub OAuth code.",
            ) from exc

        if token_resp.status_code >= 500:
            raise TransientProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message=f"GitHub OAuth temporary failure ({token_resp.status_code}).",
            )
        if token_resp.status_code >= 400:
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub OAuth rejected authorization code.",
            )

        token_data = token_resp.json()
        access_token = token_data.get("access_token") if isinstance(token_data, dict) else None
        if not isinstance(access_token, str) or not access_token:
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub OAuth response did not include an access token.",
            )

        try:
            user_resp = self._client.get(
                _GITHUB_USER_URL,
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {access_token}",
                    "X-GitHub-Api-Version": self._api_version,
                    "User-Agent": "Codebase-Onboarding-Assistant",
                },
            )
        except httpx.TimeoutException as exc:
            raise TransientProviderError(
                code=ErrorCode.UPSTREAM_TIMEOUT,
                message="GitHub user profile request timed out.",
            ) from exc
        except httpx.RequestError as exc:
            raise TransientProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="Network error fetching GitHub profile.",
            ) from exc

        if user_resp.status_code >= 500:
            raise TransientProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub user profile temporary failure.",
            )
        if user_resp.status_code != 200:
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub user profile lookup failed.",
            )

        profile_data = user_resp.json()
        if (
            not isinstance(profile_data, dict)
            or not isinstance(profile_data.get("id"), int)
            or not isinstance(profile_data.get("login"), str)
        ):
            raise PermanentProviderError(
                code=ErrorCode.GITHUB_UNAVAILABLE,
                message="GitHub user profile response was malformed.",
            )

        avatar = profile_data.get("avatar_url")
        return OAuthExchangeResult(
            access_token=access_token,
            profile=OAuthUserProfile(
                github_id=profile_data["id"],
                username=profile_data["login"],
                avatar_url=avatar if isinstance(avatar, str) else None,
            ),
        )
