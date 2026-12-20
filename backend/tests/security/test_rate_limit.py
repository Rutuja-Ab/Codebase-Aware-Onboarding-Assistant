"""Security tests for trusted-proxy IP hashing, GET /usage, and abuse throttling."""

import os
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.ratelimit import SlidingWindowRateLimiter
from app.core.security import extract_client_ip, extract_request_scheme, hash_client_ip
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.enums import UsageLimitType, UsageSubjectType
from app.models.usage_counter import UsageCounter
from app.models.user import User
from app.providers.github.oauth import FakeGitHubOAuthClient, OAuthUserProfile
from app.repositories.usage import reserve_usage_counter


def _db_url() -> str:
    direct = os.environ.get("DATABASE_URL")
    if direct:
        return direct
    env_file = resolve_default_env_file()
    if env_file is not None:
        val = parse_env_file(env_file).get("DATABASE_URL")
        if val:
            return val
    raise RuntimeError("DATABASE_URL must be configured")


def test_extract_client_ip_respects_trusted_proxy_hops_and_ignores_spoofing() -> None:
    assert (
        extract_client_ip(
            remote_addr="198.51.100.9",
            x_forwarded_for="203.0.113.1",
            trusted_proxy_hops=0,
        )
        == "198.51.100.9"
    )
    assert (
        extract_client_ip(
            remote_addr="10.0.0.1",
            x_forwarded_for="1.2.3.4, 203.0.113.55",
            trusted_proxy_hops=1,
        )
        == "203.0.113.55"
    )
    assert (
        extract_client_ip(
            remote_addr="10.0.0.1",
            x_forwarded_for="1.2.3.4, 203.0.113.55, 198.51.100.2",
            trusted_proxy_hops=2,
        )
        == "203.0.113.55"
    )
    assert (
        extract_request_scheme(
            raw_scheme="http",
            x_forwarded_proto="https",
            trusted_proxy_hops=0,
        )
        == "http"
    )
    assert (
        extract_request_scheme(
            raw_scheme="http",
            x_forwarded_proto="http, https",
            trusted_proxy_hops=1,
        )
        == "https"
    )
    assert (
        extract_request_scheme(
            raw_scheme="http",
            x_forwarded_proto="https, http, https",
            trusted_proxy_hops=2,
        )
        == "http"
    )


def test_usage_endpoint_never_stores_raw_ip_and_separates_anon_vs_signed_in() -> None:
    db_url = _db_url()
    github_id = 920_000_000 + (uuid4().int % 1_000_000)
    raw_ip = "203.0.113.77"
    salt = "test-ip-hash-salt-not-prod"
    expected_ip_hash = hash_client_ip(client_ip=raw_ip, salt=salt)
    today = datetime.now(UTC).date()

    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "test-token-encryption-key",
            "IP_HASH_SALT": salt,
            "TRUSTED_PROXY_HOPS": "1",
            "MAX_QUESTIONS_PER_DAY": "50",
            "MAX_GUIDES_PER_DAY": "5",
            "MAX_ANON_QUESTIONS_PER_IP_PER_DAY": "10",
            "MAX_REPOS_PER_USER": "3",
        }
    )
    oauth = FakeGitHubOAuthClient(
        profile=OAuthUserProfile(github_id=github_id, username=f"usage-{github_id}")
    )
    client = TestClient(create_app(settings=settings, oauth_client=oauth))

    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    try:
        # Seed 2 anonymous questions against salted IP hash; verify raw IP is never stored.
        with session_factory() as sess:
            reserve_usage_counter(
                sess,
                subject_type=UsageSubjectType.IP,
                subject_id=expected_ip_hash,
                limit_type=UsageLimitType.QUESTION,
                day=today,
                limit=10,
            )
            reserve_usage_counter(
                sess,
                subject_type=UsageSubjectType.IP,
                subject_id=expected_ip_hash,
                limit_type=UsageLimitType.QUESTION,
                day=today,
                limit=10,
            )
            sess.commit()

            raw_rows = sess.scalars(
                select(UsageCounter).where(UsageCounter.subject_id == raw_ip)
            ).all()
            assert raw_rows == []

        anon_usage = client.get("/api/v1/usage", headers={"X-Forwarded-For": f"9.9.9.9, {raw_ip}"})
        assert anon_usage.status_code == 200
        anon_body = anon_usage.json()
        assert raw_ip not in anon_usage.text
        assert expected_ip_hash not in anon_usage.text
        assert anon_body["limits"]["question"] == {"limit": 10, "used": 2, "remaining": 8}
        assert anon_body["limits"]["guide"] is None
        assert anon_body["repos"] is None

        # Spoofed leftmost X-Forwarded-For values must hit the exact same IP quota bucket.
        spoofed_usage = client.get(
            "/api/v1/usage",
            headers={"X-Forwarded-For": f"1.1.1.1, {raw_ip}"},
        )
        assert spoofed_usage.status_code == 200
        expected_question_quota = {"limit": 10, "used": 2, "remaining": 8}
        assert spoofed_usage.json()["limits"]["question"] == expected_question_quota

        # Sign in via OAuth -> GET /usage switches to user quotas & repo count.
        login_resp = client.get("/api/v1/auth/github/login", follow_redirects=False)
        state = parse_qs(urlsplit(login_resp.headers["location"]).query)["state"][0]
        client.get(f"/api/v1/auth/github/callback?code=c1&state={state}", follow_redirects=False)

        user_usage = client.get("/api/v1/usage")
        assert user_usage.status_code == 200
        user_body = user_usage.json()
        assert user_body["limits"]["question"] == {"limit": 50, "used": 0, "remaining": 50}
        assert user_body["limits"]["guide"] == {"limit": 5, "used": 0, "remaining": 5}
        assert user_body["repos"] == {"limit": 3, "used": 0}
    finally:
        with session_factory() as cleanup:
            cleanup.execute(delete(UsageCounter).where(UsageCounter.subject_id == expected_ip_hash))
            cleanup.execute(delete(User).where(User.github_id == github_id))
            cleanup.commit()
        engine.dispose()


def test_abuse_throttle_returns_429_with_retry_after_and_recovers() -> None:
    now = 1000.0
    limiter = SlidingWindowRateLimiter(window_seconds=60.0, clock_fn=lambda: now)
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": _db_url(),
            "SESSION_SECRET": "test-session-secret",
            "IP_HASH_SALT": "test-salt",
            "RATE_LIMIT_AUTH_PER_MIN": "2",
            "RATE_LIMIT_GENERAL_PER_MIN": "3",
        }
    )
    client = TestClient(
        create_app(
            settings=settings,
            oauth_client=FakeGitHubOAuthClient(),
            rate_limiter=limiter,
        )
    )

    assert client.get("/api/v1/auth/github/login", follow_redirects=False).status_code == 302
    assert client.get("/api/v1/auth/github/login", follow_redirects=False).status_code == 302

    throttled = client.get("/api/v1/auth/github/login", follow_redirects=False)
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) >= 1
    assert throttled.json()["error"]["code"] == "rate_limited"

    # General bucket stays independent and resets after 60s window passes.
    for _ in range(3):
        assert client.get("/api/v1/me").status_code == 200
    assert client.get("/api/v1/me").status_code == 429

    now += 61.0
    assert client.get("/api/v1/me").status_code == 200


def test_forwarded_headers_behind_proxy_hops_and_spoof_resistance() -> None:
    limiter = SlidingWindowRateLimiter(window_seconds=60.0, clock_fn=lambda: 2000.0)
    settings = load_settings(
        env={
            "APP_ENV": "dev",
            "APP_BASE_URL": "https://example.onrender.com",
            "DATABASE_URL": _db_url(),
            "SESSION_SECRET": "test-session-secret",
            "IP_HASH_SALT": "test-salt",
            "TRUSTED_PROXY_HOPS": "1",
            "RATE_LIMIT_AUTH_PER_MIN": "2",
        }
    )
    client = TestClient(
        create_app(
            settings=settings,
            oauth_client=FakeGitHubOAuthClient(),
            rate_limiter=limiter,
        )
    )

    # Trusted rightmost hop reports HTTPS -> OAuth state cookie must have Secure flag.
    resp1 = client.get(
        "/api/v1/auth/github/login",
        headers={
            "X-Forwarded-For": "198.51.100.99, 203.0.113.10",
            "X-Forwarded-Proto": "http, https",
        },
        follow_redirects=False,
    )
    assert resp1.status_code == 302
    assert "Secure" in resp1.headers.get("set-cookie", "")

    # Spoofing a different leftmost IP/proto must still share the trusted 203.0.113.10 bucket.
    resp2 = client.get(
        "/api/v1/auth/github/login",
        headers={
            "X-Forwarded-For": "8.8.8.8, 203.0.113.10",
            "X-Forwarded-Proto": "https, http",
        },
        follow_redirects=False,
    )
    assert resp2.status_code == 302
    assert "Secure" not in resp2.headers.get("set-cookie", "")

    # Third request (spoofing yet another leftmost IP) is still blocked by the real IP's limit.
    throttled = client.get(
        "/api/v1/auth/github/login",
        headers={"X-Forwarded-For": "4.4.4.4, 203.0.113.10"},
        follow_redirects=False,
    )
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "rate_limited"
