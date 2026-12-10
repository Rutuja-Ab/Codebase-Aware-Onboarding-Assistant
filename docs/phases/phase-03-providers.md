# Phase 3: Provider Interfaces, Fakes & Lean Job Runner

**Mode:** `PAIR`  
**Scope:** Lean Phase 3 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`NFR-6`, `NFR-7`, `NFR-17`, `API.md` §10). Status and stage updates only—lease, heartbeat, and backoff skipped for now.

---

## 1. Concept Brief

- **Dependency inversion & interfaces:** Business logic (`services/`, `worker/`) talks only to abstract `Protocol` interfaces (`EmbeddingClient`, `LLMClient`, `GitHubClient`) instead of concrete vendor SDKs. Swapping providers or testing offline becomes a simple adapter swap (`NFR-17`).
- **Deterministic fakes:** Fakes simulate provider behavior locally with zero network calls or API cost—`FakeEmbeddingClient` hashes text into unit vectors of `EMBEDDING_DIM` (`768`), `FakeLLMClient` simulates streaming and mid-stream failures, and `FakeGitHubClient` writes deterministic `.tar.gz` archives.
- **Transient vs. permanent errors:** Separating retryable failures (`TransientProviderError`: timeouts, 429, 5xx) from non-retryable ones (`PermanentProviderError`: 404, 401, private repo, dimension mismatch) prevents wasted retries on broken inputs.

---

## 2. What Was Built

1. **Provider error taxonomy & interfaces (`backend/app/providers/`):**
   - [`errors.py`](../../backend/app/providers/errors.py): `ProviderError` (reusing `ErrorCode`), `TransientProviderError` (`is_transient=True`), `PermanentProviderError` (`is_transient=False`).
   - [`embeddings/base.py`](../../backend/app/providers/embeddings/base.py): `EmbeddingClient` protocol + `validate_embedding_dimensions()`.
   - [`llm/base.py`](../../backend/app/providers/llm/base.py): `LLMClient` protocol (`generate`, `stream`) + `LLMResponse`.
   - [`github/base.py`](../../backend/app/providers/github/base.py): `GitHubClient` protocol (`get_repo_metadata`, `download_archive`) + `RepoMetadata`.
2. **Deterministic fakes (`backend/app/providers/`):**
   - [`embeddings/fake.py`](../../backend/app/providers/embeddings/fake.py): `FakeEmbeddingClient` (SHA-256 seeded unit vectors, call tracking, failure injection).
   - [`llm/fake.py`](../../backend/app/providers/llm/fake.py): `FakeLLMClient` (scripted replies, chunked streaming, pre-token & mid-stream failure injection).
   - [`github/fake.py`](../../backend/app/providers/github/fake.py): `FakeGitHubClient` & `FakeRepoFixture` (metadata checks + deterministic `.tar.gz` generation).
3. **Lean job repository & stage runner:**
   - [`repositories/jobs.py`](../../backend/app/repositories/jobs.py): `create_job`, `get_job_for_owner` (identity-checked via `repositories.owner_user_id`), `start_job`, `update_job_stage`, `succeed_job`, `fail_job`.
   - [`worker/runner.py`](../../backend/app/worker/runner.py): `run_job_stages` walks ordered stages, updates job stage/status, and catches `ProviderError`/`AppError`/unexpected errors to mark jobs `failed` cleanly.
4. **Tests (`backend/tests/`):**
   - [`unit/test_providers.py`](../../backend/tests/unit/test_providers.py): Fake determinism, dimension checks, streaming/mid-stream errors, GitHub archive & error fixtures.
   - [`integration/test_job_runner.py`](../../backend/tests/integration/test_job_runner.py): Multi-stage job execution with fakes against Postgres, failure recording, and owner-scoped `get_job_for_owner`.

---

## 3. Commands to Run

1. **Run unit tests:**
   ```powershell
   python -m pytest backend/tests/unit -v
   ```
2. **Run the full suite (unit + integration against Postgres on port `5433`):**
   ```powershell
   $env:DATABASE_URL="postgresql://rag:rag_dev_password@localhost:5433/rag"
   python -m pytest backend/tests -v
   ```
   Expected: `29 passed` (`24` unit + `5` integration).

---

## 4. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words before starting Phase 4:
1. Why do tests use fake providers?
2. What makes an error retryable?
