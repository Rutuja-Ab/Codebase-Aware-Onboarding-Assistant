"""Offline OpenAPI schema assembly and CLI export for frontend TypeScript codegen."""

import json
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pydantic.json_schema import models_json_schema


def _ensure_backend_on_path() -> None:
    backend_root = Path(__file__).resolve().parents[2]
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))


def build_openapi_schema() -> dict[str, Any]:
    """Build the FastAPI OpenAPI schema without connecting to Postgres."""
    _ensure_backend_on_path()
    from app.api.auth import build_auth_router
    from app.api.conversations import build_conversations_router
    from app.api.guides import build_guides_router
    from app.api.health import build_health_router
    from app.api.jobs import build_jobs_router
    from app.api.repos import build_repos_router
    from app.api.usage import build_usage_router
    from app.schemas.errors import ErrorBody, ErrorEnvelope

    app = FastAPI(
        title="Codebase-Aware Onboarding Assistant",
        version="0.1.0",
    )
    app.include_router(build_health_router(readiness_check=lambda: True))
    app.include_router(build_auth_router())
    app.include_router(build_repos_router())
    app.include_router(build_conversations_router())
    app.include_router(build_guides_router())
    app.include_router(build_jobs_router())
    app.include_router(build_usage_router())

    schema = app.openapi()
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    _, top_schema = models_json_schema(
        [(ErrorEnvelope, "validation"), (ErrorBody, "validation")],
        ref_template="#/components/schemas/{model}",
    )
    for name, definition in top_schema.get("$defs", {}).items():
        components.setdefault(name, definition)
    return schema


def main() -> int:
    """Print deterministic OpenAPI JSON to stdout."""
    backend_root = Path(__file__).resolve().parents[2]
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))
    print(json.dumps(build_openapi_schema(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
