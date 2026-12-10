# Phase 1: Project Scaffold & Backend Foundations (Lean)

**Mode:** DRAFT  
**Scope:** Lean Phase 1 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`NFR-9`, `NFR-14`, `NFR-17`, `NFR-18`).

---

## 1. Concept Brief

- **Layered architecture (`api → services → repositories`):** HTTP routes (`api/`), business logic (`services/`), and database queries (`repositories/`) are separated so dependencies point one way and each layer stays easy to test and swap. `chunking/` is pure (no DB or network I/O), and `providers/` sits behind interfaces.
- **Config validation at startup:** Checking all required environment variables before the server accepts traffic ensures the app fails fast on misconfiguration instead of crashing mid-request later.
- **Error envelope & single HTTP mapper:** A single exception-to-HTTP mapper converts domain errors (`AppError`), validation failures, and unexpected crashes into one consistent JSON envelope (`{"error": {"code", "message", ..., "request_id"}}`), never exposing stack traces, SQL, or secrets.
- **Request ID propagation (`contextvars`):** Attaching a unique `X-Request-ID` to every request context ties together structured JSON logs and client-facing error responses.

---

## 2. What Was Built

1. **Monorepo layout (`ARCHITECTURE.md` §6)**
   - Created the package tree under `backend/app/`, test folders under `backend/tests/`, and placeholder directories for `frontend/src/` and `eval/`.
   - Added [`.gitignore`](../../.gitignore), [`.env.example`](../../.env.example) (variable names only, no secrets), [`backend/pyproject.toml`](../../backend/pyproject.toml), and [`README.md`](../../README.md).

2. **Startup config validation ([`backend/app/core/config.py`](../../backend/app/core/config.py))**
   - Defines `Settings` (Pydantic `BaseModel`) and `load_settings()` to validate `APP_ENV`, `APP_BASE_URL`, `DATABASE_URL`, `EMBEDDING_DIM` (default `768`), `CHUNK_MAX_TOKENS` (default `512`, enforced `< 2048`), `NFR-13` limits, rate limits, and worker settings.
   - Secrets (`SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, `IP_HASH_SALT`, OAuth & provider API keys) are optional in `dev`/`test` and strictly required in `prod` (where `ENABLE_API_DOCS` must also be `false`).
   - Missing or invalid config raises `ConfigError` without echoing secret values.

3. **Request context & structured JSON logging ([`request_context.py`](../../backend/app/core/request_context.py), [`logging.py`](../../backend/app/core/logging.py))**
   - Stores `request_id` per request in a `ContextVar` and automatically includes it in every JSON log line.
   - `redact_mapping()` masks keys containing `secret`, `token`, `password`, `api_key`, `authorization`, `cookie`, `ip`, `prompt`, or `body` with `[REDACTED]`.

4. **Domain errors & single HTTP mapper ([`errors.py`](../../backend/app/core/errors.py), [`schemas/errors.py`](../../backend/app/schemas/errors.py))**
   - Defines `ErrorCode` (`StrEnum`) matching `API.md` §8.2 and typed `AppError` subclasses (`NotFoundError`, `ConflictError`, `RateLimitExceededError`, `ServiceUnavailableError`, etc.).
   - `register_exception_handlers(app)` maps `AppError`, `RequestValidationError` (400 `invalid_request` for malformed JSON, 422 `validation_error` with `details.fields` otherwise), `StarletteHTTPException`, and unhandled `Exception` (`500 internal_error`) into `ErrorEnvelope`.
   - Sets `X-Request-ID` on every error response and `Retry-After` on `429`/`503`. For `500`s, `handle_unexpected_error` re-binds `request.state.request_id` because Starlette's `ServerErrorMiddleware` sits outside HTTP middleware.

5. **App factory & health endpoints ([`main.py`](../../backend/app/main.py), [`health.py`](../../backend/app/api/health.py))**
   - `create_app()` loads and validates settings at startup, configures JSON logging, attaches the request-ID middleware, registers the error handlers, and mounts unversioned `GET /healthz` and `GET /readyz`.
   - `/readyz` accepts an injectable `readiness_check` (default `True` in Phase 1; DB + migration + embedding-dim check arrives in Phase 2) and returns `503 service_unavailable` with `"Not ready."` and no internal details on failure.

6. **Docker Compose & placeholder worker ([`docker-compose.yml`](../../docker-compose.yml), [`Dockerfile`](../../backend/Dockerfile), [`worker/__main__.py`](../../backend/app/worker/__main__.py))**
   - `docker-compose.yml` defines `db` (`pgvector/pgvector:pg16` with `pg_isready` healthcheck), `app`, and `worker` placeholder (`python -m app.worker` validates config and idles until `SIGINT`/`SIGTERM`).

7. **Unit tests (`backend/tests/unit/`)**
   - [`test_config.py`](../../backend/tests/unit/test_config.py): valid dev defaults, fail-fast on missing/invalid values, `prod` secret & docs rules.
   - [`test_errors.py`](../../backend/tests/unit/test_errors.py): error envelope format, `X-Request-ID`, `Retry-After`, validation & malformed JSON handling, no internal leakage on 500.
   - [`test_health.py`](../../backend/tests/unit/test_health.py): `/healthz` and `/readyz` healthy/unhealthy responses.
   - [`test_logging.py`](../../backend/tests/unit/test_logging.py): sensitive-field redaction and JSON log `request_id`.

---

## 3. Commands to Run

1. **Run unit tests** (from repo root `d:\Rutuja\TY\RAG`):
   ```powershell
   python -m pytest backend/tests -v
   ```
   Expected: `17 passed`.

2. **Run the API locally without Docker** (from `backend\`):
   ```powershell
   cd backend
   $env:APP_ENV="dev"
   $env:APP_BASE_URL="http://localhost:8000"
   $env:DATABASE_URL="postgresql://rag:rag_dev_password@localhost:5432/rag"
   python -m uvicorn app.main:create_app --factory --port 8000
   ```
   In another terminal:
   ```powershell
   Invoke-RestMethod http://localhost:8000/healthz
   Invoke-RestMethod http://localhost:8000/readyz
   ```
   Expected: `status : ok` for both, plus JSON request logs in the server terminal.

3. **Run with Docker Compose** (once Docker Desktop is running):
   ```powershell
   docker compose up --build
   ```
   Expected: `db` passes `pg_isready`, `app` serves on `:8000`, and `worker` logs `"Worker placeholder started (pipeline implemented in Phase 3)"`.

---

## 4. Explain-Back Quiz

Answer in your own words before moving to Phase 2:
1. Why does the app refuse to start with a bad config?
2. Why is there one place that maps errors to HTTP?

---

## 5. Task Report (§17)

- **Requirement IDs:** `NFR-9`, `NFR-14`, `NFR-17`, `NFR-18`.
- **Verification:** `python -m pytest backend/tests -v` → `17 passed` (0 failed). `ruff`, `mypy`, and `docker compose up` were not run in the sandbox (`ruff`/`mypy` not installed in current Python; Docker daemon unavailable in sandbox).
- **Decisions / assumptions:** Used `pydantic.BaseModel` + stdlib `.env` parsing in `config.py` rather than adding unapproved dependencies (`AGENTS.md` §7); secrets are optional in `dev`/`test` and required in `prod`.
