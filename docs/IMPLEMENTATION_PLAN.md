# IMPLEMENTATION PLAN: Codebase-Aware Onboarding Assistant

**Inputs:** PRD.md, ARCHITECTURE.md, DATABASE.md, API.md, AGENTS.md. **DESIGN.md was not available**, so UI phases are gated on it (Phase 0, Phase 14).
**Rules for every task:** follow AGENTS.md. One task = one small, independently verifiable pull request, with its tests. IDs like `4.2` are task IDs. No new features or technologies beyond the documents.

---

## Overview

### Ordering logic
Backend foundations → ingestion → chunking → indexing pipeline → retrieval → **early evaluation** → answering → auth/limits → API → frontend → remaining features (C++, guides, re-index, inspector) → quality gate → deployment. This follows PRD §14 (F2 → F3 Python → F4 → F10 → F5 → F3 C++ → F6 → F7 → F8/F9/F11), with auth and screens built when the first API needs them.

### Milestones
| ID | After phase | What exists |
|---|---|---|
| M0 | 0 | Decisions approved, providers and sample repos chosen |
| M1 | 6 | A public Python repo can be fully indexed from the command line |
| M2 | 8 | **First measured AST-vs-naive retrieval numbers** (your core interview proof) |
| M3 | 16 | Full vertical slice for Python: sign in → add repo → ask → cited streamed answer |
| M4 | 20 | Feature-complete MVP (C++, guides, re-index, inspector) |
| M5 | 22 | Quality gate passed (eval targets, security, injection test) |
| M6 | 24 | Public demo live, backups restored once |

### Critical path and parallelism
`0 → 1 → 2 → 3 → (4 ∥ 5) → 6 → 7 → 8 → 9 → 10 → 11 → 12 → 13 → 14 → 15 → 16`. Phases 4 and 5 can proceed in parallel. After M3, phases 17–20 are mostly independent of each other (18 needs 9; 19 needs 6 and 12; 20 needs 12). Phase 17 (C++) is the main schedule risk, so it comes after the Python slice works (A11).

---

## Phase 0: Pre-build Decisions (owner actions, no code)

**Goal:** remove blockers so the agent never builds on unapproved choices.
**Prerequisites:** none.
**Tasks**
- 0.1 Review and mark each pending decision: AD-1–9 (ARCHITECTURE §18), DB-1–11 (DATABASE §15), API-1–11 (API §17).
- 0.2 Apply the resulting edits to the earlier documents (PRD §7 roles, ARCHITECTURE §8.3/§9, PRD §8.1 entities). Create `docs/DECISIONS.md`.
- 0.3 Choose LLM and embedding providers (D5) using PRD criteria. **Fixes `EMBEDDING_DIM`, which Phase 2 needs.**
- 0.4 Choose the sample/eval repos (PRD Q1): one moderate Python repo and one moderate C++ repo with real history and issues.
- 0.5 Provide `DESIGN.md`, or approve neutral unstyled UI (AGENTS §1.3).
- 0.6 Decide hosting (AD-5) and create the GitHub OAuth app (needed in Phase 10).
- 0.7 Write CHUNKING_SPEC.md (exact Python and C++ rules) before Phase 5.
**Files:** `docs/*`. **DB/API changes:** none. **Tests:** none.
**Done when:** every decision is marked, `DECISIONS.md` exists, providers and dimension are fixed, sample repos named.

---

## Phase 1: Project Scaffold and Backend Foundations

**Goal:** an empty but disciplined, runnable project with CI.
**Serves:** NFR-9, NFR-14, NFR-17, NFR-18. **Prerequisites:** Phase 0.
**Tasks**
- 1.1 Create the monorepo structure exactly as ARCHITECTURE §6 (backend, frontend placeholder, eval, docs, compose file).
- 1.2 Backend skeleton: app factory, layered package layout, dependency and lockfile setup.
- 1.3 Configuration module: all environment variables from ARCHITECTURE §12 / API §12, validated at startup (refuse to start on invalid). `.env.example` with names only.
- 1.4 Structured logging with request ID and redaction rules (no secrets, IPs, bodies).
- 1.5 Error foundation: typed domain errors, single mapper to the API error envelope, stable code catalog (API §8.2).
- 1.6 `/healthz` and `/readyz` (readiness checks added as dependencies appear).
- 1.7 Docker compose: Postgres with pgvector extension available, `app`, `worker` (placeholder).
- 1.8 CI: lint, type check, unit tests, `.gitignore` covering secrets and build output.
- 1.9 README skeleton (setup flow, folder map).
**Files:** repo root, `backend/app/{main,core}`, `docker-compose.yml`, CI workflow, `README.md`.
**DB/API changes:** none (health endpoints only).
**Tests:** config validation (missing/invalid values fail fast), error mapper output matches the envelope, health endpoints.
**Done when:** `compose up` runs; CI is green; the app refuses to start with a bad config.

---

## Phase 2: Database Schema and Repository Layer Foundation

**Goal:** the complete schema from DATABASE.md, plus the identity-aware access pattern.
**Serves:** DATABASE §3–§7. **Prerequisites:** Phase 1, `EMBEDDING_DIM` from 0.3.
**Tasks**
- 2.1 Alembic setup. Migration: extensions, `users`, `github_credentials`, `sessions`.
- 2.2 Migration: `repositories` (constraints, sample/naive rules), `jobs` (including one-active-job partial index).
- 2.3 Migration: `chunks` (staged/published rules, natural-key partial indexes, FTS and trigram indexes, vector column at `EMBEDDING_DIM`).
- 2.4 Migration: `conversations`, `messages`, `citations`, `feedback`.
- 2.5 Migration: `onboarding_guides`, `usage_counters`; link `jobs.guide_id`.
- 2.6 Database roles: `migrator` and least-privilege `app`; compose init.
- 2.7 ORM models mirroring the schema; repository-layer pattern with **required identity arguments**; first repositories (users, sessions, repositories).
- 2.8 `/readyz` checks DB reachability, migrations current, vector dimension matches config.
**Files:** `backend/app/{db,models,repositories}`, migrations, compose init.
**DB changes:** all 12 tables. **API changes:** none.
**Tests:** every CHECK and unique constraint has a pass/fail test (integration, real Postgres); migration-from-empty test; models-versus-migrations drift check in CI; identity-required repository functions.
**Done when:** fresh database builds from migrations only; drift check clean; constraint tests pass.

---

## Phase 3: Provider Interfaces, Fakes, and the Job/Worker Framework

**Goal:** swappable external services and a reliable background job engine, with no real services yet.
**Serves:** NFR-6, NFR-7, NFR-17. **Prerequisites:** Phase 2.
**Tasks**
- 3.1 Define `LLMClient`, `EmbeddingClient`, `GitHubClient` interfaces (streaming, batching, error taxonomy: transient vs permanent).
- 3.2 Fakes: deterministic fake embeddings of `EMBEDDING_DIM`, scripted fake LLM (incl. streaming and failures), fixture-driven fake GitHub.
- 3.3 Job queue: atomic claim, lease and heartbeat, expired-lease re-queue, backoff scheduling, attempt limits.
- 3.4 Worker process entry and stage runner with progress counters and checkpoints; permanent vs transient failure handling.
- 3.5 CLI scaffold (management commands entry point).
**Files:** `backend/app/{providers,worker,cli}`, `repositories/jobs`.
**DB/API changes:** none (uses existing tables).
**Tests:** two workers never claim one job; dead worker's job is re-queued; retry with backoff; permanent error fails immediately; one active job per repo enforced.
**Done when:** a dummy job runs through stages with the fake providers, survives a simulated worker crash, and ends in the correct status.

---

## Phase 4: GitHub Ingestion (Fetch Stage)

**Goal:** safely obtain repository content, history, and issues within caps.
**Serves:** FR-2.1–2.6, NFR-7, NFR-8. **Prerequisites:** Phase 3.
**Tasks**
- 4.1 Real `GitHubClient`: repository metadata, head SHA, rate-limit handling, conditional requests, host allowlist, token handling.
- 4.2 Repo URL parser and validator (owner and name only; never fetches the URL as given).
- 4.3 Archive download at a fixed SHA with **safe extraction** (path traversal, symlinks, size/count/time limits, cleanup).
- 4.4 File filter (FR-2.6: dependencies, build output, lockfiles, binaries, generated, minified, vendored) and size-cap checks (D7).
- 4.5 Commit listing (cap 500) with the changed-files budget and fallback to message-only; issue/PR listing (cap 300).
- 4.6 Fetch stage wired into the stage runner, with temp directory lifecycle.
**Files:** `providers/github`, `services/ingestion`.
**DB/API changes:** none.
**Tests:** recorded-response tests (no network); archive attack fixtures (traversal, symlink, huge file, too many files); filter rules; caps; rate-limit pause and resume; 401 handling.
**Done when:** the fetch stage turns a fixture repo into a clean file set plus commit and issue records, and every malicious archive is rejected.

---

## Phase 5: Chunking Framework and Python Chunking

**Goal:** the core differentiator for Python, plus all non-code chunkers and the evaluation baseline.
**Serves:** FR-3.1–3.9. **Prerequisites:** Phase 0.7 (chunking spec), Phase 3 (can run in parallel with Phase 4).
**Tasks**
- 5.1 Chunk data contract (metadata per FR-3.2), chunker interface, language registry (FR-3.8), token counting, `content_hash`.
- 5.2 tree-sitter integration with per-file size/time limits.
- 5.3 Python chunker: functions, classes, methods, module constants; decorators and docstrings kept; oversize split at inner boundaries; small units merged; context header (path, parents).
- 5.4 Markdown heading chunker (FR-3.6).
- 5.5 Commit, issue, and PR record chunkers (commit text includes author and date for "who/when" queries).
- 5.6 Line-aware fallback chunker; parse-failure policy recorded as warnings (FR-3.5).
- 5.7 Naive fixed-size chunker (evaluation baseline only, FR-10.2).
**Files:** `backend/app/chunking/*`, `tests/fixtures`.
**DB/API changes:** none.
**Tests:** **golden-file tests** per chunker (input → exact chunks and metadata); never splits mid-statement; oversized and tiny unit cases; syntax-error file falls back and is recorded; deterministic output and stable hashes.
**Done when:** each chunker passes its golden suite and the chunking package imports nothing from DB, providers, or API.

---

## Phase 6: Embedding, Staging, and Publish Pipeline

**Goal:** full indexing end to end, safe against failure. **(M1)**
**Serves:** FR-2.4–2.5, FR-4.1, FR-4.6, NFR-2, NFR-6. **Prerequisites:** Phases 4 and 5.
**Tasks**
- 6.1 Real `EmbeddingClient` for the chosen provider (batching, bounded concurrency, backoff, dimension validation).
- 6.2 Chunk stage: write chunks as `staged` under the job; record fallback warnings on the job.
- 6.3 Embed stage: batch embed, **reuse embeddings by content hash**, checkpoint progress so retries resume.
- 6.4 Publish transaction: delete superseded, flip staged → published, update repository fields and counts, mark job succeeded (DATABASE §9.1).
- 6.5 Repository status lifecycle (queued → indexing → ready/failed) and failure cleanup (staged chunks, temp files).
- 6.6 CLI: `index-repo` for development.
**Files:** `services/ingestion`, `providers/embeddings`, `repositories/chunks`, `worker`, `cli`.
**DB/API changes:** none.
**Tests (integration, fake providers):** full index reaches `ready`; crash before publish leaves the previous state untouched; resume after lease expiry; embedding reuse count; dimension mismatch is a permanent failure; a failed job never leaves a repo `ready` (success criterion 9).
**Done when:** the CLI indexes your chosen Python repo against the real providers and the repo shows correct counts and `ready`.

---

## Phase 7: Hybrid Retrieval

**Goal:** structure-aware search over published chunks.
**Serves:** FR-4.2–4.5. **Prerequisites:** Phase 6.
**Tasks**
- 7.1 Query embedding and exact vector search filtered by repo and published state.
- 7.2 Keyword search (full-text) and symbol/path matching (exact and trigram).
- 7.3 Reciprocal-rank fusion of the three result lists.
- 7.4 Intent rules (history vs structure) and source-type biasing; source-type and path filters.
- 7.5 Neighbor expansion (parent symbol), de-duplication, context assembly within the token budget, numbered handles.
- 7.6 Retrieval trace output (chunk IDs and scores).
**Files:** `services/retrieval`, `repositories/chunks`.
**DB/API changes:** none. **Tests:** fusion and intent unit tests; budget and dedupe tests; integration proving staged chunks are never returned and filters work; exact-symbol query ranks the symbol first.
**Done when:** CLI retrieval on the indexed repo returns sensible, deduplicated, budget-bounded context for sample questions.

---

## Phase 8: Evaluation Harness v1

**Goal:** measure retrieval quality and the AST-versus-naive difference early. **(M2)**
**Serves:** FR-10.1, FR-10.2, FR-10.4, FR-10.5, success criterion 5. **Prerequisites:** Phase 7.
**Tasks**
- 8.1 Question-set format in `eval/questions` (question, expected files/symbols) and an initial set (≥ 15 questions) for the Python repo.
- 8.2 Runner: index the same repo under both strategies (system-owned repos), run retrieval, compute hit-rate.
- 8.3 Report writer to `eval/reports`, recording models, parameters, and commit (reproducibility).
- 8.4 CLI `run-eval` (manual, real providers).
**Files:** `eval/*`, `cli`.
**DB/API changes:** none (uses system-owned repository rows per DB-4).
**Tests:** metric calculation unit tests; runner works end to end with fake providers.
**Done when:** a committed report shows AST vs naive hit-rate for the Python repo.

---

## Phase 9: Answering Service

**Goal:** grounded, cited, streamable answers (service level, no HTTP yet).
**Serves:** FR-5.1–5.5, FR-5.7, FR-5.8, FR-10.3. **Prerequisites:** Phase 7.
**Tasks**
- 9.1 Real `LLMClient` (streaming, timeouts, retries only before the first token, concurrency cap).
- 9.2 Versioned prompt files: answer and follow-up rewrite. Repo text only in delimited data blocks.
- 9.3 Follow-up rewrite with short thread memory (D9).
- 9.4 Answer generation with numbered handles; citation extraction and validation; drop unmapped handles; `partially_unsupported`; "insufficient evidence" behavior.
- 9.5 Persistence: messages, citation snapshots, retrieval trace, token and latency metrics, `incomplete` status on failure.
- 9.6 Injection fixture repo in `eval/injection` and a prompt-structure test; add citation-validity metric to the eval runner.
**Files:** `services/answering`, `prompts/`, `providers/llm`, `eval/injection`.
**DB/API changes:** none.
**Tests:** fake-LLM unit tests (invalid handles dropped, flags set, insufficient evidence path, mid-stream failure saved as incomplete); persistence integration; prompt never places repo text in the instruction section.
**Done when:** a CLI question on the indexed repo streams a cited answer that is saved correctly, and the manual injection check passes.

---

## Phase 10: Authentication, Sessions, and Request Security

**Goal:** identities and server-side authorization, ready for the API.
**Serves:** FR-1.1–1.3, NFR-9, NFR-10, API §3. **Prerequisites:** Phase 2 and the OAuth app from 0.6.
**Tasks**
- 10.1 Session service: hashed tokens, absolute and idle expiry, signed-in and anonymous sessions, fresh session at login.
- 10.2 Token encryption service with key version (GitHub token at rest).
- 10.3 GitHub OAuth: login (validated `return_to`), callback (state check, server-side exchange), logout, `GET /me`.
- 10.4 CSRF middleware (custom header plus Origin), body-size limit, security headers.
- 10.5 Authorization helpers: identity object; repository-layer ownership predicates for every table; 404-on-inaccessible rule.
- 10.6 Request pipeline order from API §2 wired as middleware/dependencies.
**Files:** `services/auth`, `api/auth`, `core/security`, `repositories/*`.
**DB/API changes:** endpoints `/auth/*`, `/me`.
**Tests (security suite):** OAuth state mismatch; open-redirect attempts rejected; CSRF rejection; session expiry and idle timeout; tokens stored only as ciphertext; cross-user access returns 404 for every owned table.
**Done when:** you can sign in with GitHub locally, `/me` is correct, and the security suite passes.

---

## Phase 11: Usage Limits and Abuse Throttling

**Goal:** enforce D11 reliably.
**Serves:** FR-11.1–11.3, NFR-13. **Prerequisites:** Phase 10.
**Tasks**
- 11.1 Usage service: atomic reserve, refund (floored at zero), UTC day boundary, user vs hashed-IP subjects.
- 11.2 Repo-count limit and re-index cooldown checks.
- 11.3 In-process abuse throttle with the three buckets; trusted-proxy IP handling and IP hashing.
- 11.4 `GET /usage`.
**Files:** `services/usage`, `repositories/usage`, `core/ratelimit`, `api/usage`.
**DB/API changes:** `GET /usage`. **Tests:** concurrent requests cannot exceed a limit; refund rules; reset time; throttle returns `rate_limited` with `Retry-After`; raw IP never stored.
**Done when:** every limit in API §9.1 is enforced and tested.

---

## Phase 12: API: Repositories, Jobs, Sample

**Goal:** repo lifecycle through HTTP. **Serves:** F2, F8, US-2/3/13. **Prerequisites:** Phases 6, 10, 11.
**Tasks**
- 12.1 `POST /repos` (validation, limits, duplicate check, metadata call, enqueue, 202).
- 12.2 `GET /repos`, `GET /repos/{id}` (with latest job and `capabilities`).
- 12.3 `GET /jobs/{id}`, `POST /jobs/{id}/retry`.
- 12.4 `DELETE /repos/{id}` with safe cancellation of a running job and full cascade.
- 12.5 `GET /sample`.
- 12.6 Worker runs jobs triggered from the API; cancellation checkpoint (delete wins, no publish).
**Files:** `api/repos`, `api/jobs`, `services/repos`.
**DB/API changes:** endpoints per API §4.3 (except re-index).
**Tests:** error-code matrix (API §8.2); 404 for non-owners and for the sample repo on write calls; delete cascade leaves no rows; cancel-during-run never publishes.
**Done when:** with curl or the generated schema, a signed-in user can add, watch, and delete a repo.

---

## Phase 13: API: Conversations, Streaming Q&A, Citations, Feedback

**Goal:** the product's main HTTP surface. **Serves:** F5, US-4–6, US-12, FR-5.3–5.6. **Prerequisites:** Phases 9, 11, 12.
**Tasks**
- 13.1 `POST/GET /repos/{id}/conversations`, `GET /conversations/{id}` (anonymous session creation for the sample repo).
- 13.2 `POST /conversations/{id}/messages` as server-sent events: events `start/status/sources/token/done/error`, keep-alive, disconnect handling, one in-flight answer per conversation, quota reserve/refund.
- 13.3 `GET /citations/{id}` (authorized via parent) with server-built GitHub URLs.
- 13.4 `PUT /messages/{id}/feedback`.
- 13.5 `GET /repos/{id}/starter-questions` (templates plus repo structure).
**Files:** `api/conversations`, `services/answering`, `services/repos`.
**DB/API changes:** endpoints per API §4.4.
**Tests:** SSE contract tests (event order, `done` authoritative, errors before vs after stream start); `conversation_busy`; quota refund when no output; anonymous restricted to the sample repo and its own threads; citation endpoint authorization.
**Done when:** a streamed, cited answer works over HTTP for an owned repo and (once seeded) for the sample repo.

---

## Phase 14: Frontend Foundation

**Goal:** a safe, typed frontend shell. **Prerequisites:** Phase 13 schema, `DESIGN.md` (or approved neutral styling).
**Tasks**
- 14.1 Vite + React + TypeScript (strict) scaffold; router with the routes in ARCHITECTURE §4.2.
- 14.2 OpenAPI type generation; thin API client (CSRF header, error envelope mapping, no secrets).
- 14.3 Session context from `/me`; sign-in redirect and return-to-page behavior.
- 14.4 Safe Markdown renderer (no raw HTML, no remote images, https links only) used for every answer and guide.
- 14.5 Stream reader for the event protocol; shared loading, empty, and error components; error pages (S10).
- 14.6 API process serves the built frontend (same origin).
**Files:** `frontend/src/{api,lib,hooks,components,pages}`, backend static mount.
**DB/API changes:** none. **Tests:** sanitizer tests (script, raw HTML, remote image, `javascript:` links); stream parser including truncated streams; API client maps every error code.
**Done when:** the app builds, loads from the backend, shows landing and error pages, and generated types match the backend schema in CI.

---

## Phase 15: Frontend: Landing, Repositories, Add, Indexing Progress

**Goal:** screens S1–S4. **Serves:** US-1–3, US-13, US-15. **Prerequisites:** Phases 12, 14.
**Tasks**
- 15.1 S1 landing and sign-in, sample link.
- 15.2 S2 repo list: status badges, indexed SHA, quota display, delete with confirmation (mention that backups retain data until they expire).
- 15.3 S3 add repo with inline validation messages for each error code.
- 15.4 S4 progress by stage with counts, polling only while active, warnings list, retry action.
**DB/API changes:** none. **Tests:** component tests for every loading, empty, and error state in PRD §10; polling stops when finished.
**Done when:** a user can sign in, add a repo, watch it index, and see it ready.

---

## Phase 16: Frontend: Ask Workspace and Source Viewer (M3)

**Goal:** screens S5–S6. **Serves:** US-4–7, US-12, FR-5.3. **Prerequisites:** Phases 13, 15.
**Tasks**
- 16.1 Chat thread with streaming answers, status phases, provisional sources replaced by the final `done` result.
- 16.2 Citation rendering (markers converted only outside code and only if present in the citation list); incomplete and partially-unsupported indicators.
- 16.3 S6 source viewer: snippet fetched on demand, GitHub link.
- 16.4 Source-type filter, starter questions, feedback buttons, quota indicator, limit and busy messages.
- 16.5 Thread list and resume.
**Tests:** citation rendering rules; stream error and retry UX ("Try again" never auto-retries); quota and rate-limit messaging; minimal end-to-end smoke (fake providers).
**Done when (M3):** you can sign in, add a Python repo, ask questions, and open citations end to end.

---

## Phase 17: C++ Chunking

**Goal:** second language, without disturbing Python. **Serves:** FR-3.10–3.14, A11. **Prerequisites:** M3, C++ section of the chunking spec.
**Tasks**
- 17.1 C++ chunker: classes, structs, free and member functions, enums; namespaces and templates as context; qualified names.
- 17.2 Declaration/definition linking by qualified symbol name; retrieval expansion uses it.
- 17.3 Macro-heavy or unparseable regions fall back and are recorded.
- 17.4 Configurable C++ extensions.
- 17.5 Index the C++ eval repo and add its first questions.
**Files:** `chunking/cpp`, `services/retrieval`, `eval/questions`.
**DB/API changes:** none (columns already exist).
**Tests:** golden C++ files (templates, nested namespaces, overloads, header/implementation pairs, macros); Python goldens unchanged; linking test in retrieval.
**Done when:** the C++ repo indexes and answers questions, and the Python suite is untouched.

---

## Phase 18: Onboarding Guides

**Goal:** F6 end to end. **Serves:** FR-6.1–6.4, US-8/9. **Prerequisites:** Phases 9, 12 (and 14–16 for the screen).
**Tasks**
- 18.1 Section definitions and per-section retrieval profiles (FR-6.1).
- 18.2 Guide generation job: sequential sections, per-section citation validation, "insufficient evidence" text, progress, resume from the last finished section.
- 18.3 Guide completion transaction and retention of the latest 3 versions.
- 18.4 Endpoints: `POST/GET /repos/{id}/guides`, `GET /guides/{id}`, `GET /guides/{id}/download` (Sources appendix).
- 18.5 S7 guide screen: progress, versions, regenerate, download.
**DB/API changes:** endpoints per API §4.5.
**Tests:** every section cited or marked insufficient; resume after failure; pruning; guide quota and refund; download contains server-built links; owner-only access.
**Done when:** guides generate on both a Python and a C++ repo with every section cited.

---

## Phase 19: Incremental Re-index and Repo Settings

**Goal:** F7. **Serves:** FR-7.1–7.3, US-10, success criterion 10. **Prerequisites:** Phases 6, 12.
**Tasks**
- 19.1 Incremental job: re-chunk the new archive, reuse embeddings by content hash, replace changed and deleted files' chunks.
- 19.2 New commits since the indexed SHA; issues updated since (conditional requests).
- 19.3 `POST /repos/{id}/reindex` (not-ready, in-progress, cooldown errors).
- 19.4 S9 settings screen: re-index, delete, index metadata.
**Tests:** **equivalence test:** incremental result equals a fresh full index at the same SHA; repo stays queryable during the job; a failed re-index leaves the old index and `ready` status; deleted files lose chunks; no duplicates.
**Done when:** re-indexing a changed repo is fast, correct, and equivalent to a full index.

---

## Phase 20: Chunk Inspector

**Goal:** F9. **Serves:** FR-9.1–9.2, US-11, J6. **Prerequisites:** Phases 12, 14.
**Tasks**
- 20.1 `GET /repos/{id}/files` (filters, pagination, method summary) and `GET /repos/{id}/files/chunks`.
- 20.2 S8 screen: file picker, chunk list, method label, fallback file listing.
**Tests:** open for the sample repo and owner only, 404 otherwise; no embeddings or hashes in responses; pagination and filters.
**Done when (M4):** all MVP features exist and the inspector clearly shows AST splits versus fallback for both languages.

---

## Phase 21: Sample Repo and Anonymous Journey

**Goal:** J6 works without sign-in. **Serves:** US-14, D10. **Prerequisites:** Phases 13, 20.
**Tasks**
- 21.1 CLI `seed-sample` (idempotent; system-owned repo; server token).
- 21.2 Anonymous session flow end to end, per-IP quota, landing link.
- 21.3 CLI `cleanup`: expired sessions and anonymous threads, old usage counters and jobs, orphan staged chunks.
**Tests:** anonymous can only read and ask on the sample repo, cannot reach guides, re-index, delete; IP-based quota survives cookie clearing; cleanup removes exactly the expired data.
**Done when:** a fresh browser with no sign-in can ask cited questions and open the inspector on the sample repo.

---

## Phase 22: Evaluation Completion and Quality Gate (M5)

**Goal:** prove the quality criteria. **Serves:** success criteria 4–8. **Prerequisites:** Phases 17–21.
**Tasks**
- 22.1 Expand to ≥ 30 questions across ≥ 2 repos (Python and C++).
- 22.2 Full runs: AST vs naive per language; citation validity; injection check with the real model.
- 22.3 Owner spot-check of 20 answers (recorded).
- 22.4 If targets are missed, tune retrieval parameters or chunking **only with before/after measurements**.
- 22.5 Commit final reports.
**Done when:** hit-rate ≥ 80%, AST beats naive on both languages, citation validity ≥ 95%, spot-check ≥ 80%, injection test passes. Any miss is documented honestly in the README.

---

## Phase 23: Hardening and NFR Verification

**Goal:** confidence before going public. **Prerequisites:** Phase 22.
**Tasks**
- 23.1 Measure NFR-1 (first-token latency), NFR-2 (indexing time near the cap), NFR-3 (incremental time). Optimize only what misses the target.
- 23.2 Security review against ARCHITECTURE §14 and AGENTS §10: headers and CSP, secret-leak scan, dependency audit, log redaction check.
- 23.3 Failure drills: kill the worker mid-job, provider outage, GitHub rate limit, DB restart.
- 23.4 UI audit against PRD §10 states; basic accessibility (keyboard, contrast).
- 23.5 Remove dead code; confirm docs match behavior.
**Tests:** full security suite, drills as automated integration tests where feasible.
**Done when:** all NFR targets are met or documented, with no open high-severity findings.

---

## Phase 24: Deployment and Operations (M6)

**Goal:** public demo with recoverable data. **Serves:** D8, NFR-18. **Prerequisites:** Phase 23, hosting decision.
**Tasks**
- 24.1 Production compose, image build in CI, reverse proxy with HTTPS.
- 24.2 Server-side secrets handling, migrations run before the new version takes traffic.
- 24.3 Seed the sample repo in production; schedule `cleanup`.
- 24.4 Nightly backups, off-host and encrypted; **one full restore drill** and the post-restore checklist (DATABASE §14).
- 24.5 External uptime check on `/healthz` and `/readyz`.
**Done when:** the demo URL works over HTTPS for an anonymous visitor and a signed-in user, and a restore into a scratch database has been verified.

---

## Phase 25: Documentation and Portfolio Finish

**Goal:** make the project interview-ready.
**Tasks**
- 25.1 Complete README: setup in one flow, architecture, design decisions (why AST chunking, hybrid retrieval, one database), providers and exact models, **evaluation table**, **Known limitations and tradeoffs**.
- 25.2 Sync PRD/ARCHITECTURE/DATABASE/API with what was actually built. Close out `DECISIONS.md`.
- 25.3 Record a short demo walkthrough (J6, citations, inspector, eval numbers).
- 25.4 Fill the resume bullet with your measured numbers.
**Done when:** a stranger can run it from the README, and every claim on your resume is backed by a committed report.

---

## Recommended First Task

**Task 1.1: Create the repository scaffold** exactly as ARCHITECTURE §6 describes (folders, `docs/` with the five documents plus `DECISIONS.md`, empty compose file, `.gitignore` covering secrets and build output). It depends on nothing pending, carries no risk, and every later task builds on it.

**In parallel, you (not the agent) should start Phase 0:** Task 0.3 (pick providers, which fixes the embedding dimension Phase 2 needs) and 0.4 (name the Python and C++ sample repos) are the two items that would otherwise block the schema and evaluation work.
