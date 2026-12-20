"""Integration tests for rate-limited lazy retention cleanup (Task 3)."""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.core.security import hash_session_token
from app.db.session import create_db_engine, create_session_factory
from app.main import create_app
from app.models.session import Session as SessionModel
from app.services.repos.maintenance import LazyCleanupCoordinator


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


def test_lazy_cleanup_runs_at_most_once_per_interval() -> None:
    db_url = _db_url()
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    token_hash = hash_session_token(f"expired-lazy-{uuid4().hex}")
    now_utc = datetime.now(UTC)

    try:
        with session_factory() as sess:
            sess.add(
                SessionModel(
                    user_id=None,
                    token_hash=token_hash,
                    created_at=now_utc - timedelta(hours=4),
                    expires_at=now_utc - timedelta(hours=2),
                    last_seen_at=now_utc - timedelta(hours=3),
                )
            )
            sess.commit()

        coordinator = LazyCleanupCoordinator()
        disabled = coordinator.run_if_due(session_factory, interval_hours=0, now_monotonic=100.0)
        assert disabled is None

        first = coordinator.run_if_due(session_factory, interval_hours=6, now_monotonic=100.0)
        assert first is not None
        assert first.expired_sessions >= 1

        # Insert another expired session and verify calls within 6 hours are skipped.
        token_hash_2 = hash_session_token(f"expired-lazy-2-{uuid4().hex}")
        with session_factory() as sess:
            sess.add(
                SessionModel(
                    user_id=None,
                    token_hash=token_hash_2,
                    created_at=now_utc - timedelta(hours=4),
                    expires_at=now_utc - timedelta(hours=2),
                    last_seen_at=now_utc - timedelta(hours=3),
                )
            )
            sess.commit()

        skipped = coordinator.run_if_due(
            session_factory,
            interval_hours=6,
            now_monotonic=100.0 + 3600.0,
        )
        assert skipped is None
        with session_factory() as sess:
            assert (
                sess.scalar(select(SessionModel).where(SessionModel.token_hash == token_hash_2))
                is not None
            )

        # Once 6 hours elapse, cleanup runs again and removes the expired row.
        second = coordinator.run_if_due(
            session_factory,
            interval_hours=6,
            now_monotonic=100.0 + (6 * 3600.0) + 1.0,
        )
        assert second is not None
        assert second.expired_sessions >= 1
        with session_factory() as sess:
            assert (
                sess.scalar(select(SessionModel).where(SessionModel.token_hash == token_hash_2))
                is None
            )
    finally:
        engine.dispose()


def test_http_requests_trigger_lazy_cleanup_but_healthz_does_not() -> None:
    db_url = _db_url()
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    token_hash = hash_session_token(f"expired-http-{uuid4().hex}")
    now_utc = datetime.now(UTC)

    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": db_url,
            "SESSION_SECRET": "test-session-secret",
            "CLEANUP_INTERVAL_HOURS": "6",
        }
    )

    try:
        with session_factory() as sess:
            sess.add(
                SessionModel(
                    user_id=None,
                    token_hash=token_hash,
                    created_at=now_utc - timedelta(hours=4),
                    expires_at=now_utc - timedelta(hours=2),
                    last_seen_at=now_utc - timedelta(hours=3),
                )
            )
            sess.commit()

        app = create_app(settings=settings, enable_lazy_cleanup=True)
        client = TestClient(app)

        # /healthz must never trigger DB cleanup (protects Neon auto-suspend).
        assert client.get("/healthz").status_code == 200
        app.state.cleanup_coordinator.join_active()
        with session_factory() as sess:
            assert (
                sess.scalar(select(SessionModel).where(SessionModel.token_hash == token_hash))
                is not None
            )

        # Normal API traffic triggers cleanup once in the background.
        assert client.get("/api/v1/me").status_code == 200
        app.state.cleanup_coordinator.join_active()
        with session_factory() as sess:
            assert (
                sess.scalar(select(SessionModel).where(SessionModel.token_hash == token_hash))
                is None
            )
    finally:
        engine.dispose()
