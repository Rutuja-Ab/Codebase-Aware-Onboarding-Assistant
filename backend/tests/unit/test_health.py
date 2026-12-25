"""Unit tests for unversioned /healthz and /readyz endpoints (API §4.7)."""

from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.main import create_app


def _test_settings() -> Settings:
    return load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": "postgresql://user:pass@localhost:5432/rag",
        }
    )


def test_healthz_returns_ok_and_request_id() -> None:
    client = TestClient(create_app(settings=_test_settings()))
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


def test_healthz_head_returns_ok_for_uptime_monitors() -> None:
    client = TestClient(create_app(settings=_test_settings()))
    response = client.head("/healthz")

    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["X-Request-ID"]


def test_readyz_returns_ok_when_ready() -> None:
    client = TestClient(create_app(settings=_test_settings(), readiness_check=lambda: True))
    response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_returns_503_without_internal_details_when_not_ready() -> None:
    client = TestClient(create_app(settings=_test_settings(), readiness_check=lambda: False))
    response = client.get("/readyz")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "service_unavailable"
    assert body["error"]["message"] == "Not ready."
    assert "details" not in body["error"]
