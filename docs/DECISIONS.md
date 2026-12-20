# DECISIONS

Append-only log. Newest entries at the bottom of each section. Owner: Rutu.

---

## 2026-12-10: Bulk approval of pending decisions

The owner approved **all proposed defaults** in these tables. Their "Proposed" status in the source documents is superseded by this file:

| Group | Source | Status |
|---|---|---|
| D1–D11 | PRD.md §0 | Approved (D1 Python+FastAPI, D2 Python+C++, D3–D4, D6–D11 as listed; **D5 resolved below**) |
| AD-1 to AD-9 | ARCHITECTURE.md §18 | Approved as proposed. AD-2 (React + TypeScript) confirmed by the owner, who will learn it. AD-5 (single VM + compose) is approved as a default and **revisited at Phase 24**. |
| DB-1 to DB-11 | DATABASE.md §15 | Approved as proposed. **DB-11 resolved:** the chunk inspector is readable on the sample repo by anyone. |
| API-1 to API-11 | API.md §17 | Approved as proposed. **API-11 resolved** (follows DB-11). |

---

## 2026-12-10: D5 resolved (providers)

| Item | Decision |
|---|---|
| Provider | Google Gemini API through one Google AI Studio key (free tier for development) |
| Embeddings | `gemini-embedding-001`, output dimension **768** (the model supports reduced dimensions; 768 is one of its recommended sizes). **`EMBEDDING_DIM=768`.** |
| LLM | A current Gemini "Flash"-class model, chosen at Phase 9. Exact model name recorded in the README and in every eval report. |
| Verify on the day | Model availability, free-tier rate limits, and terms change. Confirm them when creating the key. If the embedding model is replaced, choose its successor and keep 768 dimensions if supported. If not, update `EMBEDDING_DIM` **before** Phase 2 migrations. |
| Chunk size | The embedding model has a 2,048-token input limit. Keep `CHUNK_MAX_TOKENS` well below it (default 512). |
| Privacy caveat | Free-tier usage may be used by the provider to improve its products. Only **public repository text and the user's questions** are sent. The UI disclosure required by NFR-12 must say so. Never send anything private. |
| Interfaces | Unchanged. Everything stays behind `LLMClient` and `EmbeddingClient` (NFR-17), so switching providers later is a config and adapter change. |

---

## 2026-12-10: Environment and scope

- Development machine: **Windows**. Docker is **not installed yet**: install Docker Desktop (needs WSL2) before Phase 1. Fallback if Docker cannot run: a managed Postgres with pgvector, via `DATABASE_URL`.
- Coding agent: Antigravity. `AGENTS.md` stays at the repository root.
- Time budget: **2 days**. The current iteration scope is defined in `docs/LEARNING_PATH.md` under "2-Day Scope". It overrides the phase order in IMPLEMENTATION_PLAN.md for now.
- Sample repos: **Python: `psf/requests`** (proposed default, owner may change). **C++: undecided**, not needed until Phase 17.

---

## Required document edits (first, small, doc-only task for the agent)

Apply exactly these, nothing else. Mention each in the task report.

**PRD.md**
1. §0 decisions table: set D5 to the Gemini decision above.
2. §7 roles table: add a row, "Chunk inspector on the sample repo (read-only)": anonymous ✅, signed-in ✅.
3. §8.1 entities:
   - Remove `EvalQuestion` (questions live in Git, DB-1).
   - Chunk: remove "linked declaration/definition chunk id" (DB-3). Add `state`, `job_id`, `chunk_index`, `content_hash`, `item_state`, `labels`.
   - Citation: belongs to a message **or** a guide, and stores a snapshot (`label`, `source_type`, `file_path`, lines, `commit_sha`, `issue_number`, `snippet`), not a chunk reference (DB-2, DB-8).
   - Message: add `status`, `partially_unsupported`, `model`, `prompt_version`, `retrieval_trace`.
   - Repository: add `chunking_strategy`, `is_sample`; owner may be null for system-owned repos (DB-4).
   - Add entities `Session`, `GitHubCredential`, `UsageCounter` (as defined in DATABASE.md).

**ARCHITECTURE.md**
4. §7.1: remove `eval_questions` from the table list.
5. §8.3 rule 5: inspector is available to the owner, and to anyone for the sample repo.
6. §9 endpoint table: replace with API.md §4 (adds job retry, starter questions, `GET /citations/{id}`, `PUT` feedback).
7. §5.2: incremental re-index re-chunks the new archive and reuses embeddings by content hash (API-9).
8. §12: `EMBEDDING_DIM` default 768. §18: mark AD-1 to AD-9 approved.

**DATABASE.md / API.md**
9. DATABASE §15 and API §17: mark all decisions approved, DB-11 and API-11 resolved.
10. DATABASE §1: note vector dimension 768.

**AGENTS.md**
11. §1 rule 4: replace "Proposed or pending" wording with "any decision not listed as approved in `docs/DECISIONS.md`".

---

## 2026-12-12: Sample Python repository updated to `pallets/itsdangerous`

- **Change:** Replaced `psf/requests` with `pallets/itsdangerous` as the primary Python sample/eval repository (approved by owner under the 2026-12-10 entry `"owner may change"`).
- **Reason:** `pallets/itsdangerous` produces ~208 AST chunks and ~87 naive chunks (~295 chunks total across both strategies vs. 2,700+ for `psf/requests`), allowing Milestone M2 evaluation and CLI Q&A testing to complete within Gemini Free Tier quotas.

---

## 2026-12-12: Phase 9 Gemini Flash model selected (`gemini-3.8-flash`)

- **Change:** Selected `gemini-3.8-flash` as the default `LLM_MODEL` for `GeminiLLMClient` and CLI `ask` (per D5: *"chosen at Phase 9. Exact model name recorded in the README"*).
- **Reason:** Verified active via `/v1beta/models` on the project API key (`gemini-2.5-flash` returned HTTP 404 due to deprecation).

---

## 2026-12-13: C++ eval repository (`Tessil/ordered-map`) & pre-deployment Docker/loopback notes

- **C++ eval/sample target:** Confirmed `Tessil/ordered-map` (`eval/questions/tessil_ordered_map.json`, 15 questions) as the C++ evaluation repository (tree-sitter C++ chunking yielded `812` AST chunks across `19` files vs. `179` naive chunks at commit `88b7a58f5e9be7f87998bbcbdd3865023738ef92`).
- **Docker multi-stage packaging:** Updated `backend/Dockerfile` and `docker-compose.yml` to build `frontend/dist` inside a `node:22-alpine` stage and copy it into `/repo/frontend/dist` alongside `/repo/backend`, matching `backend/app/main.py` SPA resolution.
- **Dev loopback origin allowance:** In non-`prod` environments (`APP_ENV=dev`/`test`), `expand_local_dev_origins` allows `http://localhost:<port>` <-> `http://127.0.0.1:<port>` loopback variants for CSRF origin validation; `prod` enforces the exact configured `APP_BASE_URL` origin.
- **Deferred item (`react-router-dom`):** Kept `react-router-dom@^6.28.0` pending owner approval for a major bump to `v7`, and documented the `npm audit --omit=dev` advisory transparently in `README.md`.

---

## 2026-12-18: Pre-deployment global daily question cap & Compose hardening

- **Global daily question cap (`MAX_GLOBAL_QUESTIONS_PER_DAY`):** Added an optional deployment-wide daily question quota (`subject_type='global'` in `usage_counters` via Alembic migration `0006_global_usage_subject`) configured to `18` by default in `docker-compose.prod.yml` so live Free-Tier demos (`20 RPD`) degrade cleanly with `429 quota_exceeded` (`details.limit="global_question"`) and walkthrough guidance rather than hitting upstream provider errors. Pre-output failures refund both caller and global counters.
- **Compose & DB-role documentation:** Added `json-file` container log rotation (`10m` × `3`) to all services in `docker-compose.prod.yml`, kept `POSTGRES_PASSWORD` as the single password source, and documented in `README.md` that production Compose connects as the single `POSTGRES_USER` owner role for demo simplicity rather than separate `migrator`/`app` DB roles (`DATABASE §7`).

---

## 2026-12-20: Optional in-process worker for free-tier single-container hosting

- **Deviation from two-process default (`ARCHITECTURE §2`):** Added `RUN_WORKER_IN_PROCESS` (default `false`) and `WORKER_POLL_SECONDS` (default `5.0`) so free single-container web hosts such as Render Free Web Service (no free background worker tier) can start `InProcessWorker` inside FastAPI's `lifespan`.
- **Behavior & database-sleep protection:** Reuses `run_worker_cycle` (`FOR UPDATE SKIP LOCKED` claims + `300s` lease recovery), wakes immediately on job enqueue endpoints (`POST /repos`, `/reindex`, `/guides`, `/jobs/{id}/retry`), and parks without polling Postgres once `has_pending_jobs` is false (backing off only when future/pending jobs remain) so auto-suspending databases like Neon stay asleep even if `/healthz` is monitored. When `RUN_WORKER_IN_PROCESS=true`, startup skips blocking `$PORT` on `verify_startup_embedding_dimension` so cold boots bind immediately and `/readyz` continues checking DB readiness. Local dev and Docker Compose keep `RUN_WORKER_IN_PROCESS=false`.
- **Port & trusted proxy handling:** Updated `backend/Dockerfile` to bind `0.0.0.0:${PORT:-8000}`, added `extract_request_scheme` respecting `TRUSTED_PROXY_HOPS` (`X-Forwarded-Proto`) alongside `extract_client_ip`, and passed the resolved request scheme into `cookie_secure_flag`.
- **Lazy retention cleanup (`CLEANUP_INTERVAL_HOURS`, default `6`):** Added `LazyCleanupCoordinator` triggered asynchronously on non-health HTTP requests and after completed in-process worker jobs so retention sweeps run without an idle DB timer that would keep Neon compute awake.
- **Neon DB resilience:** Added `DB_POOL_SIZE` (default `5`), `DB_MAX_OVERFLOW` (default `5`), `DB_SSL_REQUIRE` (default `false`), and `open_session_with_retry` (one reconnect retry when an idle database drops a pooled socket at request start).
