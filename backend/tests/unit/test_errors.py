"""Unit tests for typed domain errors and the global error envelope mapper (API §1.2, §8.2)."""

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.core.config import load_settings
from app.core.errors import ErrorCode, NotFoundError, RateLimitExceededError
from app.main import create_app


class _DemoPayload(BaseModel):
    count: int


def _create_test_client() -> TestClient:
    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": "postgresql://user:pass@localhost:5432/rag",
        }
    )
    app = create_app(settings=settings)
    router = APIRouter()

    @router.get("/_test/not-found")
    async def trigger_not_found() -> None:
        raise NotFoundError("Repository not found.")

    @router.get("/_test/rate-limit")
    async def trigger_rate_limit() -> None:
        raise RateLimitExceededError(
            code=ErrorCode.QUOTA_EXCEEDED,
            message="Daily question limit reached.",
            retry_after=120,
            details={"limit": "question", "resets_at": "2026-12-11T00:00:00Z"},
        )

    @router.post("/_test/validate")
    async def trigger_validation(payload: _DemoPayload) -> dict[str, int]:
        return {"count": payload.count}

    @router.get("/_test/crash")
    async def trigger_crash() -> None:
        raise RuntimeError("secret database detail must not leak")

    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_domain_error_maps_to_envelope_with_request_id() -> None:
    client = _create_test_client()
    response = client.get("/_test/not-found", headers={"X-Request-ID": "req-123"})

    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "req-123"
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Repository not found.",
            "request_id": "req-123",
        }
    }


def test_rate_limit_error_sets_retry_after_header_and_details() -> None:
    client = _create_test_client()
    response = client.get("/_test/rate-limit")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "120"
    body = response.json()
    assert body["error"]["code"] == "quota_exceeded"
    assert body["error"]["retry_after"] == 120
    assert body["error"]["details"]["limit"] == "question"
    assert body["error"]["request_id"]


def test_validation_and_malformed_json_use_error_envelope() -> None:
    client = _create_test_client()
    csrf_headers = {
        "X-Requested-By": "web-app",
        "Origin": "http://localhost:8000",
    }

    bad_field = client.post(
        "/_test/validate",
        json={"count": "not-an-int"},
        headers=csrf_headers,
    )
    assert bad_field.status_code == 422
    assert bad_field.json()["error"]["code"] == "validation_error"
    assert bad_field.json()["error"]["details"]["fields"][0]["field"] == "count"

    bad_json = client.post(
        "/_test/validate",
        content="{broken",
        headers={**csrf_headers, "Content-Type": "application/json"},
    )
    assert bad_json.status_code == 400
    assert bad_json.json()["error"]["code"] == "invalid_request"


def test_unexpected_error_hides_internal_exception_details() -> None:
    client = _create_test_client()
    response = client.get("/_test/crash")

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert "secret database detail" not in body["error"]["message"]
    assert body["error"]["request_id"]
    assert response.headers["X-Request-ID"] == body["error"]["request_id"]
