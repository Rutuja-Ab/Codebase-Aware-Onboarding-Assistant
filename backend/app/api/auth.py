"""Authentication and current-user endpoints under /api/v1 (API §6)."""

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.api.dependencies import (
    OAUTH_STATE_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    cookie_secure_flag,
    get_caller_identity,
    get_db_session,
    get_oauth_client,
    get_session_secret,
    get_settings,
    get_token_encryptor,
)
from app.core.config import Settings
from app.core.security import (
    OAuthStateError,
    sign_oauth_state,
    verify_oauth_state_cookie,
)
from app.providers.errors import ProviderError
from app.providers.github.oauth import GitHubOAuthClient
from app.repositories.users import get_user_by_id, upsert_user
from app.schemas.auth import MeResponse, UserSummary
from app.services.auth.identity import CallerIdentity, require_session
from app.services.auth.sessions import (
    create_signed_in_session,
    revoke_session,
    store_github_token,
)

_OAUTH_STATE_TTL_SECONDS = 600


def _error_redirect(reason: str, *, secure: bool) -> RedirectResponse:
    response = RedirectResponse(url=f"/?auth_error={reason}", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/", secure=secure, samesite="lax")
    return response


def build_auth_router() -> APIRouter:
    """Create the /api/v1 authentication and /me router."""
    router = APIRouter(prefix="/api/v1", tags=["auth"])

    @router.get("/auth/github/login")
    def github_login(
        return_to: str | None = None,
        settings: Settings = Depends(get_settings),
        oauth_client: GitHubOAuthClient = Depends(get_oauth_client),
    ) -> RedirectResponse:
        secret = get_session_secret(settings)
        state_value, signed_cookie = sign_oauth_state(
            secret=secret,
            return_to=return_to,
            ttl_seconds=_OAUTH_STATE_TTL_SECONDS,
        )
        authorize_url = oauth_client.build_authorize_url(state=state_value)
        response = RedirectResponse(url=authorize_url, status_code=status.HTTP_302_FOUND)
        response.set_cookie(
            key=OAUTH_STATE_COOKIE_NAME,
            value=signed_cookie,
            max_age=_OAUTH_STATE_TTL_SECONDS,
            httponly=True,
            secure=cookie_secure_flag(settings),
            samesite="lax",
            path="/",
        )
        return response

    @router.get("/auth/github/callback")
    def github_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        db: Session = Depends(get_db_session),
        settings: Settings = Depends(get_settings),
        oauth_client: GitHubOAuthClient = Depends(get_oauth_client),
    ) -> RedirectResponse:
        secure = cookie_secure_flag(settings)
        secret = get_session_secret(settings)
        encryptor = get_token_encryptor(settings)

        if error == "access_denied":
            return _error_redirect("access_denied", secure=secure)

        try:
            safe_return_to = verify_oauth_state_cookie(
                secret=secret,
                cookie_value=request.cookies.get(OAUTH_STATE_COOKIE_NAME),
                query_state=state,
            )
        except OAuthStateError:
            return _error_redirect("state_mismatch", secure=secure)

        if error is not None or not code:
            return _error_redirect("provider_error", secure=secure)

        try:
            exchange = oauth_client.exchange_code(code=code)
        except ProviderError:
            return _error_redirect("provider_error", secure=secure)

        user = upsert_user(
            db,
            github_id=exchange.profile.github_id,
            username=exchange.profile.username,
            avatar_url=exchange.profile.avatar_url,
        )
        store_github_token(
            db,
            user_id=user.id,
            access_token=exchange.access_token,
            encryptor=encryptor,
        )
        raw_session_token, _active = create_signed_in_session(
            db,
            user_id=user.id,
            lifetime_hours=settings.session_lifetime_hours,
        )
        db.commit()

        response = RedirectResponse(url=safe_return_to, status_code=status.HTTP_302_FOUND)
        response.delete_cookie(key=OAUTH_STATE_COOKIE_NAME, path="/", secure=secure, samesite="lax")
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=raw_session_token,
            max_age=settings.session_lifetime_hours * 3600,
            httponly=True,
            secure=secure,
            samesite="lax",
            path="/",
        )
        return response

    @router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
    def logout(
        request: Request,
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
        settings: Settings = Depends(get_settings),
    ) -> Response:
        require_session(caller)
        revoke_session(db, raw_token=request.cookies.get(SESSION_COOKIE_NAME))
        db.commit()
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            secure=cookie_secure_flag(settings),
            samesite="lax",
        )
        return response

    @router.get("/me", response_model=MeResponse)
    def read_current_user(
        caller: CallerIdentity = Depends(get_caller_identity),
        db: Session = Depends(get_db_session),
    ) -> MeResponse:
        if caller.user_id is None:
            return MeResponse(user=None)
        user = get_user_by_id(db, user_id=caller.user_id)
        if user is None:
            return MeResponse(user=None)
        return MeResponse(
            user=UserSummary(
                id=user.id,
                github_id=user.github_id,
                username=user.username,
                avatar_url=user.avatar_url,
            )
        )

    return router
