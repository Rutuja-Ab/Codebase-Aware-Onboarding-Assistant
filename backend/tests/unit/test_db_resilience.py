"""Unit tests for Neon-resilient database pool config, SSL options, and dropped-connection retry."""

from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import OperationalError

from app.db.session import create_db_engine, open_session_with_retry


def test_create_db_engine_applies_pre_ping_pool_size_and_ssl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, dict[str, object]]] = []

    def fake_create_engine(url: str, **kwargs: object) -> str:
        captured.append((url, dict(kwargs)))
        return "fake-engine"

    monkeypatch.setattr("app.db.session.create_engine", fake_create_engine)

    res1 = create_db_engine(
        "postgresql://user:pass@host.neon.tech/neondb",
        pool_size=3,
        max_overflow=2,
        ssl_require=True,
    )
    assert res1 == "fake-engine"
    assert captured[0][1]["pool_pre_ping"] is True
    assert captured[0][1]["pool_size"] == 3
    assert captured[0][1]["max_overflow"] == 2
    assert captured[0][1]["connect_args"] == {"sslmode": "require"}

    # Preserve existing sslmode in URL without duplicating connect_args.
    create_db_engine(
        "postgresql://user:pass@host.neon.tech/neondb?sslmode=require",
        pool_size=4,
        max_overflow=1,
        ssl_require=True,
    )
    assert captured[1][1]["connect_args"] == {}


def test_open_session_with_retry_recovers_from_single_dropped_connection() -> None:
    dropped_session = MagicMock()
    dropped_session.execute.side_effect = OperationalError(
        "SELECT 1",
        {},
        Exception("server closed the connection unexpectedly"),
    )
    healthy_session = MagicMock()

    factory = MagicMock(side_effect=[dropped_session, healthy_session])

    result = open_session_with_retry(factory)
    assert result is healthy_session
    assert factory.call_count == 2
    dropped_session.invalidate.assert_called_once()
    dropped_session.close.assert_called_once()
    healthy_session.execute.assert_called_once()


def test_open_session_with_retry_raises_on_persistent_drop() -> None:
    s1 = MagicMock()
    s1.execute.side_effect = OperationalError("SELECT 1", {}, Exception("connection reset"))
    s2 = MagicMock()
    s2.execute.side_effect = OperationalError("SELECT 1", {}, Exception("connection reset"))
    factory = MagicMock(side_effect=[s1, s2])

    with pytest.raises(OperationalError):
        open_session_with_retry(factory)
    assert factory.call_count == 2
    s1.invalidate.assert_called_once()
    s2.invalidate.assert_called_once()
