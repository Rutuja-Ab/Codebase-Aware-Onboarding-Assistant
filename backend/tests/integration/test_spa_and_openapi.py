"""Integration tests for FastAPI same-origin SPA serving, CSP, and OpenAPI schema sync."""

import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.openapi import build_openapi_schema
from app.core.config import load_settings, parse_env_file, resolve_default_env_file
from app.main import create_app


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


def test_spa_static_serving_fallback_csp_and_api_404_isolation(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body>SPA</body></html>", encoding="utf-8"
    )
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    settings = load_settings(
        env={
            "APP_ENV": "test",
            "APP_BASE_URL": "http://localhost:8000",
            "DATABASE_URL": _db_url(),
            "RATE_LIMIT_GENERAL_PER_MIN": "500",
        }
    )
    app = create_app(
        settings=settings,
        readiness_check=lambda: True,
        frontend_dist_dir=dist_dir,
    )
    client = TestClient(app, raise_server_exceptions=False)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "SPA" in root_resp.text
    assert "script-src 'self'" in root_resp.headers["Content-Security-Policy"]

    spa_route = client.get("/repos/123/inspector")
    assert spa_route.status_code == 200
    assert "SPA" in spa_route.text

    asset_resp = client.get("/assets/app.js")
    assert asset_resp.status_code == 200
    assert "console.log('ok');" in asset_resp.text

    missing_api = client.get("/api/v1/does-not-exist")
    assert missing_api.status_code == 404
    assert missing_api.json()["error"]["code"] == "not_found"
    assert (
        missing_api.headers["Content-Security-Policy"]
        == "default-src 'none'; frame-ancestors 'none'"
    )

    traversal = client.get("/../pyproject.toml")
    assert "[project]" not in traversal.text


def test_generated_frontend_schema_contains_backend_openapi_paths_and_error_envelope() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    schema_ts = repo_root / "frontend" / "src" / "api" / "schema.ts"
    assert schema_ts.is_file()
    content = schema_ts.read_text(encoding="utf-8")

    openapi_schema = build_openapi_schema()
    assert "ErrorEnvelope" in openapi_schema["components"]["schemas"]
    assert "ErrorEnvelope:" in content

    for path in (
        "/api/v1/me",
        "/api/v1/usage",
        "/api/v1/sample",
        "/api/v1/repos",
        "/api/v1/conversations/{conversation_id}/messages",
    ):
        assert path in openapi_schema["paths"]
        assert f'"{path}"' in content
