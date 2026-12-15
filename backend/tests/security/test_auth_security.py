"""Security tests for GitHub OAuth state, open redirects, CSRF, sessions, and token encryption."""

import os
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.security import TokenEncryptor, hash_session_token
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.github_credential import GitHubCredential
from app.models.session import Session as SessionModel
from app.models.user import User
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.services.auth.sessions import (
    create_signed_in_session,
    load_github_token,
    resolve_session,
)

_CSRF_HEADERS = {
    "X-Requested-By": "web-app",
    "Origin": "http://localhost:8000",
}


def _db_url() -> str:
    direct = os.environ.get("DATABASE_URL")
    if direct:
        return direct
    env_file = resolve_default_env_file()
    if env_file is not None:
        val = parse_env_file(env_file).get("DATABASE_URL")
        if val:
            return val
    raise RuntimeError("DATABASE_URL must be configured to run auth security tests")


def _build_auth_test_client(
    *,
    github_id: int,
    oauth_token: str = "gho_super_secret_oauth_token_123",
    max_request_body_kb: int = 64,
) -> tuple[TestClient, str]:
    db_url = _db_url()
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret-not-for-prod",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key-not-for-prod",
            "MAX_REQUEST_BODY_KB": str(max_request_body_kb),
        }
    )
    oauth = FakeGitHubOAuthClient(
        access_token=oauth_token,
        profile=OAuthUserProfile(
            github_id=github_id,
            username=f"secuser-{github_id}",
            avatar_url="https://avatars.githubusercontent.com/u/999",
        ),
    )
    app = create_app(settings=settings, oauth_client=oauth)
    return TestClient(app, raise_server_exceptions=False), db_url


def _cleanup_user(db_url: str, github_id: int) -> None:
    engine = create_db_engine(db_url)
    try:
        with create_session_factory(engine)() as session:
            session.execute(delete(User).where(User.github_id == github_id))
            session.commit()
    finally:
        engine.dispose()


def test_oauth_flow_encrypts_token_hashes_session_and_prevents_fixation() -> None:
    github_id = 900_000_000 + (uuid4().int % 1_000_000)
    raw_oauth_secret = "gho_plaintext_must_not_appear_in_db"
    client, db_url = _build_auth_test_client(
        github_id=github_id,
        oauth_token=raw_oauth_secret,
    )
    try:
        # 1. GET /me returns user=null when signed out (API-1).
        me_anon = client.get("/api/v1/me")
        assert me_anon.status_code == 200
        assert me_anon.json() == {"user": None}
        assert me_anon.headers["X-Content-Type-Options"] == "nosniff"
        assert me_anon.headers["X-Frame-Options"] == "DENY"

        # 2. Start OAuth login with safe return_to -> 302 to GitHub with state cookie.
        login_resp = client.get(
            "/api/v1/auth/github/login?return_to=/repos/my-project",
            follow_redirects=False,
        )
        assert login_resp.status_code == 302
        auth_location = login_resp.headers["location"]
        parsed_auth = urlsplit(auth_location)
        assert parsed_auth.netloc == "github.com"
        query_params = parse_qs(parsed_auth.query)
        assert query_params.get("prompt") == ["select_account"]
        state = query_params["state"][0]

        # 3. OAuth state mismatch must fail cleanly -> redirect /?auth_error=state_mismatch.
        bad_cb = client.get(
            f"/api/v1/auth/github/callback?code=code1&state=wrong-{state}",
            follow_redirects=False,
        )
        assert bad_cb.status_code == 302
        assert bad_cb.headers["location"] == "/?auth_error=state_mismatch"
        assert "rag_session" not in bad_cb.cookies

        # 4. Re-start OAuth login with valid state and complete callback.
        login_resp2 = client.get(
            "/api/v1/auth/github/login?return_to=/repos/my-project",
            follow_redirects=False,
        )
        state2 = parse_qs(urlsplit(login_resp2.headers["location"]).query)["state"][0]
        good_cb = client.get(
            f"/api/v1/auth/github/callback?code=valid-code-1&state={state2}",
            follow_redirects=False,
        )
        assert good_cb.status_code == 302
        assert good_cb.headers["location"] == "/repos/my-project"
        first_cookie = client.cookies.get("rag_session")
        assert first_cookie is not None

        # 5. GET /me returns signed-in user without leaking any token.
        me_authed = client.get("/api/v1/me")
        assert me_authed.status_code == 200
        me_body = me_authed.json()
        assert me_body["user"]["github_id"] == github_id
        assert raw_oauth_secret not in me_authed.text

        # 6. Verify DB stores ONLY ciphertext token and ONLY hashed session cookie.
        engine = create_db_engine(db_url)
        try:
            with create_session_factory(engine)() as session:
                user_row = session.scalar(select(User).where(User.github_id == github_id))
                assert user_row is not None
                cred = session.scalar(
                    select(GitHubCredential).where(GitHubCredential.user_id == user_row.id)
                )
                assert cred is not None
                assert raw_oauth_secret.encode("utf-8") not in cred.token_ciphertext

                encryptor = TokenEncryptor(secret="test-token-encryption-key-not-for-prod")
                assert (
                    load_github_token(session, user_id=user_row.id, encryptor=encryptor)
                    == raw_oauth_secret
                )

                sess_row = session.scalar(
                    select(SessionModel).where(
                        SessionModel.token_hash == hash_session_token(first_cookie)
                    )
                )
                assert sess_row is not None
        finally:
            engine.dispose()

        # 7. Fresh login issues a brand-new session token (anti-fixation).
        login_resp3 = client.get("/api/v1/auth/github/login", follow_redirects=False)
        state3 = parse_qs(urlsplit(login_resp3.headers["location"]).query)["state"][0]
        client.get(
            f"/api/v1/auth/github/callback?code=valid-code-2&state={state3}",
            follow_redirects=False,
        )
        second_cookie = client.cookies.get("rag_session")
        assert second_cookie is not None
        assert second_cookie != first_cookie

        # 8. Logout removes active session but preserves stored GitHub credential (API §6.3).
        logout_resp = client.post("/api/v1/auth/logout", headers=_CSRF_HEADERS)
        assert logout_resp.status_code == 204
        assert client.get("/api/v1/me").json() == {"user": None}
    finally:
        _cleanup_user(db_url, github_id)


def test_open_redirect_attempts_fall_back_to_safe_default() -> None:
    github_id = 901_000_000 + (uuid4().int % 1_000_000)
    client, db_url = _build_auth_test_client(github_id=github_id)
    try:
        for malicious in (
            "https://evil.example/steal",
            "//evil.example/steal",
            "javascript:alert(1)",
        ):
            login_resp = client.get(
                f"/api/v1/auth/github/login?return_to={malicious}",
                follow_redirects=False,
            )
            state = parse_qs(urlsplit(login_resp.headers["location"]).query)["state"][0]
            cb = client.get(
                f"/api/v1/auth/github/callback?code=ok&state={state}",
                follow_redirects=False,
            )
            assert cb.status_code == 302
            assert cb.headers["location"] == "/repos"
    finally:
        _cleanup_user(db_url, github_id)


def test_csrf_rejection_and_body_size_limit_enforced() -> None:
    github_id = 902_000_000 + (uuid4().int % 1_000_000)
    client, db_url = _build_auth_test_client(github_id=github_id, max_request_body_kb=1)
    try:
        # Missing X-Requested-By -> 403 csrf_failed.
        missing_hdr = client.post("/api/v1/auth/logout", headers={"Origin": "http://localhost:8000"})
        assert missing_hdr.status_code == 403
        assert missing_hdr.json()["error"]["code"] == "csrf_failed"

        # Wrong Origin -> 403 csrf_failed.
        bad_origin = client.post(
            "/api/v1/auth/logout",
            headers={"X-Requested-By": "web-app", "Origin": "https://attacker.example"},
        )
        assert bad_origin.status_code == 403
        assert bad_origin.json()["error"]["code"] == "csrf_failed"

        # Valid CSRF with non-prod loopback alias (127.0.0.1:8000 for localhost:8000) passes CSRF.
        loopback_ok = client.post(
            "/api/v1/auth/logout",
            headers={"X-Requested-By": "web-app", "Origin": "http://127.0.0.1:8000"},
        )
        assert loopback_ok.status_code == 401

        # Different port on loopback -> still rejected with 403 csrf_failed.
        wrong_port = client.post(
            "/api/v1/auth/logout",
            headers={"X-Requested-By": "web-app", "Origin": "http://127.0.0.1:9999"},
        )
        assert wrong_port.status_code == 403
        assert wrong_port.json()["error"]["code"] == "csrf_failed"

        # Valid CSRF headers without session -> 401 unauthenticated.
        unauth = client.post("/api/v1/auth/logout", headers=_CSRF_HEADERS)
        assert unauth.status_code == 401
        assert unauth.json()["error"]["code"] == "unauthenticated"

        # Oversized body -> 413 payload_too_large.
        oversized = client.post(
            "/api/v1/auth/logout",
            content="x" * 2048,
            headers=_CSRF_HEADERS,
        )
        assert oversized.status_code == 413
        assert oversized.json()["error"]["code"] == "payload_too_large"
    finally:
        _cleanup_user(db_url, github_id)


def test_session_absolute_expiry_and_idle_timeout() -> None:
    db_url = _db_url()
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    db_session: Session = session_factory()
    try:
        user = User(
            github_id=903_000_000 + (uuid4().int % 1_000_000),
            username="expiry-user",
        )
        db_session.add(user)
        db_session.flush()

        t0 = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
        raw_token, _active = create_signed_in_session(
            db_session,
            user_id=user.id,
            lifetime_hours=48,
            now=t0,
        )

        # Active at +2h updates last_seen_at.
        resolved = resolve_session(
            db_session,
            raw_token=raw_token,
            idle_hours=24,
            now=t0 + timedelta(hours=2),
        )
        assert resolved is not None

        # Idle for >= 24h from last_seen_at -> expired and deleted.
        idle_expired = resolve_session(
            db_session,
            raw_token=raw_token,
            idle_hours=24,
            now=t0 + timedelta(hours=26),
        )
        assert idle_expired is None

        # Separate session testing absolute expiry even when kept active within idle window.
        raw_token2, _ = create_signed_in_session(
            db_session,
            user_id=user.id,
            lifetime_hours=48,
            now=t0,
        )
        assert (
            resolve_session(
                db_session,
                raw_token=raw_token2,
                idle_hours=24,
                now=t0 + timedelta(hours=20),
            )
            is not None
        )
        assert (
            resolve_session(
                db_session,
                raw_token=raw_token2,
                idle_hours=24,
                now=t0 + timedelta(hours=40),
            )
            is not None
        )
        assert (
            resolve_session(
                db_session,
                raw_token=raw_token2,
                idle_hours=24,
                now=t0 + timedelta(hours=48),
            )
            is None
        )
    finally:
        db_session.rollback()
        db_session.close()
        engine.dispose()
