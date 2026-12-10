# Phase 2: Database Schema & Repository Foundation (Lean)

**Mode:** `DRAFT` (schema, Alembic migration, ORM models, identity-aware repositories, `/readyz`) + `YOU` (write 3 constraint tests yourself)  
**Scope:** Lean Phase 2 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`DATABASE.md` §3.1, §3.4–§3.6, §6–§7, §11–§12).

---

## 1. Concept Brief

- **Primary keys, foreign keys, and `CASCADE` deletes:** Using database-generated UUIDs avoids guessable IDs, while `ON DELETE CASCADE` ensures deleting a user or repository automatically deletes its jobs and chunks in one transaction (`FR-8.2`).
- **`CHECK` constraints & partial unique indexes:** Putting domain invariants in Postgres (`status` enums, 40-hex SHAs, `jobs_one_active_per_repo`, `repos_one_sample`, `chunks_nk_*`) gives defense-in-depth—even if application code has a bug, Postgres refuses corrupt state.
- **Staged vs. published chunks:** Indexing writes `staged` chunks tied to `job_id` (invisible to retrieval queries), then flips them to `published` and clears `job_id` atomically during publish (`NFR-6`, `FR-7.3`).
- **`content_hash` on chunks:** Hashing chunk text and identifying metadata lets re-indexing reuse existing embeddings instead of re-paying API calls (`ARCHITECTURE.md` §7.4).

---

## 2. What Was Built (`DRAFT`)

1. **Dependencies ([`backend/pyproject.toml`](../../backend/pyproject.toml)):** Added `sqlalchemy`, `alembic`, `psycopg2-binary`, and `pgvector`.
2. **Database foundation (`backend/app/db/`):**
   - [`base.py`](../../backend/app/db/base.py): `Base` (`DeclarativeBase`) with consistent constraint/index naming conventions.
   - [`session.py`](../../backend/app/db/session.py): `create_db_engine()` and `create_session_factory()`.
   - [`readiness.py`](../../backend/app/db/readiness.py): `verify_startup_embedding_dimension()` (blocks startup if `chunks.embedding` dimension differs from `EMBEDDING_DIM`) and `check_database_readiness()` (checks `SELECT 1`, `alembic_version` at head, and `vector(768)` for `/readyz`).
3. **ORM models for the 4 lean tables (`backend/app/models/`):**
   - [`enums.py`](../../backend/app/models/enums.py): Single-source `StrEnum` definitions matching `DATABASE.md` §3 `CHECK` lists.
   - [`user.py`](../../backend/app/models/user.py): `users` table (`github_id` unique).
   - [`repository.py`](../../backend/app/models/repository.py): `repositories` table with `is_sample`, `chunking_strategy`, status/SHA/non-negative `CHECK`s, `repos_owner_name_uk` (`NULLS NOT DISTINCT`), `repos_one_sample`, and `repos_owner_list`.
   - [`job.py`](../../backend/app/models/job.py): `jobs` table with `jobs_one_active_per_repo`, `jobs_claim`, `jobs_lease`, `jobs_by_repo` (Note: `guide_id` FK is deferred until `onboarding_guides` is added in a later migration).
   - [`chunk.py`](../../backend/app/models/chunk.py): `chunks` table with `Vector(768)`, generated `tsvector` (`search_vector`), staged/published `CHECK`s, source-type `CHECK`s, natural-key partial unique indexes (`chunks_nk_file`, `chunks_nk_commit`, `chunks_nk_issue`), GIN FTS index, and GIN trigram indexes.
4. **Alembic migrations (`backend/alembic.ini`, `backend/app/db/migrations/`):**
   - [`env.py`](../../backend/app/db/migrations/env.py): Loads `DATABASE_URL` from `Settings` and registers `Base.metadata`.
   - [`0001_lean_core_schema.py`](../../backend/app/db/migrations/versions/0001_lean_core_schema.py): Enables `vector` and `pg_trgm` extensions and creates `users`, `repositories`, `jobs`, and `chunks` reading `EMBEDDING_DIM` at migration time.
5. **Identity-aware repositories (`backend/app/repositories/`):**
   - [`users.py`](../../backend/app/repositories/users.py): `get_user_by_id`, `get_user_by_github_id`, `upsert_user`.
   - [`repositories.py`](../../backend/app/repositories/repositories.py): `get_repository_for_caller` (returns `None` for non-owners and non-sample system repos), `list_repositories_for_owner`, `get_sample_repository`, `create_repository`, `delete_repository_for_owner`.
6. **App wiring & tests:** Wired DB readiness and startup dimension check in [`main.py`](../../backend/app/main.py), added [`test_schema_metadata.py`](../../backend/tests/unit/test_schema_metadata.py) (unit tests), and added rollback-isolated DB fixtures in [`conftest.py`](../../backend/tests/integration/conftest.py).

---

## 3. Your Turn (`YOU` Mode): Write 3 Constraint Tests

Create `backend/tests/integration/test_constraints.py` using the `db_session` fixture in [`conftest.py`](../../backend/tests/integration/conftest.py) and write **3 tests** proving Postgres enforces these rules (expecting `sqlalchemy.exc.IntegrityError` when violated):

1. **One active job per repo (`jobs_one_active_per_repo`):** Insert a `User` and `Repository`, insert a `Job` with `status="queued"` (or `"running"`), `session.flush()`, then try inserting a second active `Job` for the same `repo_id` and assert `pytest.raises(IntegrityError)`. (Also verify a new queued job succeeds if the first one is `"succeeded"` or `"failed"`!)
2. **Staged/published chunk rules (`chunks`):** Verify that inserting a `Chunk` with `state="published"` and `embedding=None` raises `IntegrityError`, OR inserting `state="staged"` with `job_id=None` raises `IntegrityError`.
3. **Sample repo / ready status rule (`repositories`):** Verify that inserting a `Repository` with `is_sample=True` and a non-null `owner_user_id` raises `IntegrityError` (or `status="ready"` without `indexed_sha` / `embedding_model` / `embedding_dim`).

*Tip:* Remember to call `session.flush()` inside `with pytest.raises(IntegrityError):` so SQLAlchemy sends the `INSERT` to Postgres immediately, and call `session.rollback()` afterward if you run another statement in the same test!

---

## 4. Commands to Run

1. **Run unit tests** (no Docker needed yet):
   ```powershell
   python -m pytest backend/tests/unit -v
   ```
   Expected: `20 passed`.

2. **Start Postgres (`pgvector/pgvector:pg16`) via Docker Compose:**
   ```powershell
   docker compose up -d db
   docker compose ps
   ```
   Wait until `db` shows `(healthy)`.

3. **Run Alembic migration against Postgres:**
   ```powershell
   cd backend
   $env:APP_ENV="dev"
   $env:APP_BASE_URL="http://localhost:8000"
   $env:DATABASE_URL="postgresql://rag:rag_dev_password@localhost:5433/rag"
   python -m alembic upgrade head
   ```
   Expected: `Running upgrade  -> 0001_lean_core_schema`.

4. **Check `/readyz` against the migrated DB:**
   ```powershell
   python -m uvicorn app.main:create_app --factory --port 8000
   ```
   In another terminal:
   ```powershell
   Invoke-RestMethod http://localhost:8000/readyz
   ```
   Expected: `status : ok`.

5. **Run your 3 constraint tests** (after you write `backend/tests/integration/test_constraints.py`):
   ```powershell
   $env:DATABASE_URL="postgresql://rag:rag_dev_password@localhost:5433/rag"
   python -m pytest backend/tests/integration -v
   ```
   Expected: `3 passed`.

---

## 5. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words before starting Phase 3:
1. How does the database stop two active jobs on one repo?
2. Why store `content_hash` on chunks?
