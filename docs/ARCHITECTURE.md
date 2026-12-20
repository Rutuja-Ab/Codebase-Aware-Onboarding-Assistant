# ARCHITECTURE: Codebase-Aware Onboarding Assistant

**Status:** Draft v0.1 · **Source of truth:** PRD.md v1.0 · **Audience:** Coding agent and product owner

---

## 0. Document Notes

- **Inputs:** PRD.md. **DESIGN.md was not available when this was written.** This document therefore defines UI *structure* (routes, state, rendering rules) but not visual design. If DESIGN.md conflicts with anything here, DESIGN.md wins on visuals and this document wins on technical structure.
- **[AD#]** = Architecture Decision. Items marked **Proposed** extend or interpret the PRD and need owner approval (listed in §18). Everything else follows directly from approved PRD decisions (D1–D11).
- No code appears here. Names of modules, tables, and endpoints are contracts for the agent.

---

## 1. Architecture Summary

**Principle:** a modular monolith. One backend codebase, run as two processes (API and worker), backed by one Postgres database, plus a static single-page frontend. No message broker, no cache server, no search engine, no microservices.

```mermaid
flowchart LR
  B[Browser SPA] -->|HTTPS, cookie session| API[FastAPI API process]
  API --> DB[(Postgres + pgvector)]
  W[Worker process] --> DB
  API -->|enqueue job row| DB
  W -->|tarball, commits, issues| GH[GitHub API]
  W -->|embed| EMB[Embedding provider]
  API -->|embed query| EMB
  API -->|generate, stream| LLM[LLM provider]
  W -->|generate guide| LLM
  B -->|OAuth redirect| GH
```

**Deployable units (3):** `app` (API plus built frontend), `worker`, `db`. Optional fourth: a reverse proxy for HTTPS in the public deployment.

**Why a monolith:** one developer, one database, one deployment, shared domain logic between API and worker. Splitting adds failure modes without solving a problem this product has.

---

## 2. Recommended Tech Stack

| Layer | Choice | Reasoning |
|---|---|---|
| Language/runtime | Python 3.12+ | D1. Best ecosystem for parsing and RAG. |
| Web framework | FastAPI + Uvicorn | D1. Async, native streaming, automatic OpenAPI schema. |
| Validation | Pydantic (bundled with FastAPI) | Single source for request/response/config schemas. |
| Database | PostgreSQL 16+ with pgvector | D6. Vectors, full-text, relational data, and the job queue in one system. |
| ORM/migrations | SQLAlchemy 2.x + Alembic | Mature, explicit migrations, typed models. |
| Job queue | **Postgres-backed queue** (jobs table, worker polls with row locking) | Avoids Redis/Celery. Sufficient for a handful of concurrent jobs. |
| Code parsing | tree-sitter (Python and C++ grammars) | A12. One library, one interface, both languages. |
| Keyword search | Postgres full-text search + trigram matching on symbol/file names | Satisfies FR-4.2 without a separate search engine. |
| Frontend | React + TypeScript + Vite (SPA) | No SEO or SSR need. Static build is trivial to serve. |
| Frontend server state | TanStack Query | Caching, retries, polling for job status. |
| Routing | React Router | Maps directly to screens S1–S10. |
| Markdown rendering | A Markdown renderer plus an HTML sanitizer | Required for safe rendering of answers and guides (§4.4). |
| HTTP client (backend) | One HTTP client library (`httpx` sync `Client`) | For GitHub and provider calls where no official SDK is used. |
| Packaging | `pyproject`-based, one lockfile per language | Reproducible builds. |
| Quality tools | Ruff (lint/format), mypy or pyright, pytest; ESLint, Vitest | Standard, low-config. |
| Containers | Docker + one `docker-compose` file | D8. |
| CI | GitHub Actions | Free for public repos, where the code lives anyway. |

**Deliberately not used (MVP):** Redis, Celery, Kafka, Elasticsearch/OpenSearch, a separate vector database, Kubernetes, GraphQL on our own API, server-side rendering, an ORM-less rewrite, LangChain-style orchestration frameworks. Retrieval and prompting are small enough to own directly, which also makes them easier to explain and evaluate.

---

## 3. Backend Architecture

### 3.1 Layering (dependency direction is one-way)

```
api (routes) → services (business logic) → repositories (DB access)
                     ↓
              providers (LLM, embeddings, GitHub) via interfaces
chunking (pure functions, no I/O)  ←  used by ingestion service
```

- **api:** HTTP concerns only (parsing, auth dependency, status codes, streaming). No business logic.
- **services:** auth, repos, ingestion, retrieval, answering, guides, usage limits. Own all rules from the PRD.
- **repositories:** the *only* layer that issues queries. Every repo-scoped query takes the caller's identity (see §8.3).
- **providers:** `LLMClient`, `EmbeddingClient`, `GitHubClient` interfaces (NFR-17) with real and fake implementations. Fakes are used in tests and the eval harness smoke runs.
- **chunking:** pure, deterministic, no network or DB. This is what makes it unit-testable with golden files.

### 3.2 Processes
- **API process:** serves REST, SSE streams, and the built SPA.
- **Worker process:** same codebase, different entry command. Claims jobs, runs the ingestion pipeline. Concurrency is configurable (default: 1 job at a time, bounded parallel embedding calls within it).
- **Management commands (CLI, no admin UI per A7):** seed/index the sample repo, run evaluation, purge expired anonymous sessions and old usage counters.

### 3.3 Job queue design
- `jobs` rows carry type (full/incremental), repo, stage, status, attempt count, lease expiry, heartbeat, error, progress counters.
- A worker claims a queued job atomically and holds a time-limited lease, renewing it by heartbeat. An expired lease means the worker died, so the job is re-queued (NFR-6).
- **One active job per repo** is enforced by a database constraint, preventing concurrent index/re-index.
- Retries: transient errors (rate limit, timeout, 5xx) retry with exponential backoff and jitter up to a cap. Permanent errors (repo not found, over size cap) fail immediately with a user-readable reason.

### 3.4 Background work vs request work
| Work | Where |
|---|---|
| Indexing, re-indexing | Worker |
| Guide generation | Worker (long, multi-call). The UI polls progress per section (FR-6, §10.1 of PRD). |
| Answering a question | API process, streamed (short and interactive) |
| Cleanup of expired anonymous sessions, counters | Management command run on a schedule by the host |

---

## 4. Frontend Architecture

### 4.1 Shape
Single-page app, static build, served by the API process in production (one origin: no CORS, simple cookies). In development, Vite's dev server proxies `/api` to the backend.

### 4.2 Routes → screens
| Route | Screen |
|---|---|
| `/` | S1 Landing/Sign-in |
| `/repos` | S2 Repositories |
| `/repos/new` | S3 Add Repository |
| `/repos/:id/indexing` | S4 Indexing Progress |
| `/repos/:id` | S5 Ask (default workspace view) |
| `/repos/:id/guide` | S7 Onboarding Guide |
| `/repos/:id/inspector` | S8 Chunk Inspector |
| `/repos/:id/settings` | S9 Repo Settings |
| `/sample` | S5 on the sample repo (anonymous allowed) |
| `*` | S10 Error pages |

S6 Source Viewer is a side panel/modal inside S5 and S7, not a route.

### 4.3 State and data
- **Server state** (repos, jobs, guides, quota): TanStack Query. Job status is polled at a short interval only while a job is active.
- **Chat streaming:** a `fetch` with a streamed response read incrementally. Events: `token`, `sources`, `done`, `error`. Not WebSocket: SSE-style one-way streaming is enough.
- **Local UI state:** component state only. No global state library.
- **API types:** generated from the backend's OpenAPI schema so frontend and backend cannot drift.

### 4.4 Rendering safety (security-critical)
Answers and guides contain text derived from untrusted repositories.
- Render Markdown with **raw HTML disabled**, then sanitize.
- **Do not load remote images or media** from model output (blocks data exfiltration via image URLs).
- External links open with `noopener noreferrer`. Only `https` links are rendered as links.
- Citations render from the structured citation list returned by the server, never by parsing URLs out of model text.

---

## 5. Data Flow

### 5.1 Full indexing (J1)
1. Browser submits repo URL → API validates format, checks the user's quota and repo limit, fetches repo metadata (existence, visibility, size estimate, default branch, head SHA). Rejects early if over cap (FR-2.2).
2. API creates a `repositories` row (status `queued`) and a `jobs` row, returns immediately.
3. Worker claims the job and runs stages, updating progress counters after each:
   1. **Fetch:** download the repository archive at the head SHA to a temporary directory (one request instead of thousands). Enforce size limits during download and extraction. Also fetch capped commits, issues, PRs.
   2. **Parse/chunk:** walk files (ignoring paths per FR-2.6), dispatch each to a chunker by language/extension, producing chunks with metadata. Failures fall back to the text chunker and are recorded.
   3. **Embed:** batch chunk texts, call the embedding provider with bounded concurrency. Reuse existing embeddings for chunks whose content hash is unchanged (§7.4).
   4. **Publish:** in **one database transaction**, make the staged chunks visible, remove superseded chunks, set the repo's indexed SHA and counts, and set status `ready`.
4. Temporary files are deleted on success *and* failure (A9).
5. Browser polls the job and navigates to the workspace when `ready`.

### 5.2 Incremental re-index (J5)
Same pipeline without relying on GitHub's compare endpoint (API-9): check the current head SHA, download and re-chunk the archive at that SHA, reuse existing embeddings by content hash (§7.4) so only new or changed chunks are embedded, and fetch new commits and updated issues. The publish step replaces the published chunks with the newly staged set atomically. Until publish, queries keep seeing the old published chunks (FR-7.3).

### 5.3 Asking a question (J2, J3)
1. Browser POSTs the question to the conversation endpoint (anonymous allowed only on the sample repo).
2. API checks identity/ownership, then the daily quota, then records usage.
3. **Rewrite** follow-up into a standalone query using recent thread messages (skipped for the first message).
4. **Classify intent** with simple rules (history-oriented vs structure-oriented, FR-4.5) to set source-type weighting. No extra LLM call.
5. **Retrieve** (see §11.2), assemble context within budget, assign each chunk a numbered handle.
6. **Generate** with the LLM, streaming tokens to the client.
7. **Validate citations:** map handles to chunk IDs, drop any handle that was not supplied (FR-5.7), and flag the answer "partially unsupported" if a claim loses its support.
8. **Persist** the assistant message, validated citations, token usage, latency, and the retrieval trace (retrieved chunk IDs and scores).
9. Final `done` event carries the validated text and citation list, which the UI uses to replace any provisional rendering.

### 5.4 Guide generation (J4)
1. API enqueues a guide job after quota check. Worker runs it.
2. For each fixed section (FR-6.1): run section-specific retrieval, generate that section with citations, validate citations, store progress.
3. If a section has insufficient evidence, it states so (FR-6.2).
4. Assemble the sections into one Markdown document, store as a new version tied to the indexed SHA, and prune to the latest 3 (A5).

---

## 6. Folder Structure

Monorepo, one Git repository.

```
/
├── backend/
│   ├── app/
│   │   ├── main                  # app factory, middleware, router mounting
│   │   ├── api/                  # route modules: auth, repos, jobs, conversations, guides, chunks, usage
│   │   ├── core/                 # config, logging, errors, security helpers, request context
│   │   ├── db/                   # session handling, base models, migrations (alembic/)
│   │   ├── models/               # ORM models, one per PRD entity
│   │   ├── schemas/              # Pydantic request/response schemas
│   │   ├── repositories/         # all DB queries, identity-aware
│   │   ├── services/
│   │   │   ├── auth/
│   │   │   ├── repos/
│   │   │   ├── ingestion/        # pipeline stages, file filtering, GitHub fetch orchestration
│   │   │   ├── retrieval/        # query rewrite, intent rules, hybrid search, fusion, context assembly
│   │   │   ├── answering/        # prompt building, streaming, citation validation
│   │   │   ├── guides/
│   │   │   └── usage/            # quota checks and counters
│   │   ├── chunking/             # base interface, python, cpp, markdown, records, fallback, naive (eval baseline)
│   │   ├── providers/            # llm/, embeddings/, github/ — interface + real + fake
│   │   ├── prompts/              # versioned prompt templates (plain text files)
│   │   ├── worker/               # job claiming, lease/heartbeat, stage runner
│   │   └── cli/                  # management commands
│   └── tests/                    # unit/, integration/, security/, fixtures/ (incl. golden chunk files)
├── frontend/
│   └── src/
│       ├── pages/                # one per route (§4.2)
│       ├── components/           # chat, citation, source viewer, progress, quota indicator
│       ├── api/                  # generated types + thin client
│       ├── hooks/
│       └── lib/                  # markdown rendering + sanitization, stream reader
├── eval/
│   ├── questions/                # per-repo question sets with expected files/symbols
│   ├── injection/                # planted-instruction test repo fixtures
│   └── reports/                  # recorded run results (committed)
├── docs/                         # PRD.md, ARCHITECTURE.md, other specs
├── docker-compose.yml
├── .env.example                  # names only, no real values
└── README.md
```

**Rules:** `chunking/` imports nothing from `db/`, `providers/`, or `api/`. `api/` never imports `repositories/` directly. Prompts live in `prompts/`, never inline in services.

---

## 7. Database Interaction

### 7.1 Tables
One table per PRD §8.1 entity: `users`, `repositories`, `jobs` (IndexJob plus guide jobs), `chunks`, `conversations`, `messages`, `citations`, `feedback`, `onboarding_guides`, `usage_counters`. Additions:
- **`sessions`:** server-side sessions for signed-in users *and* anonymous visitors (nullable user).
- **`github_credentials`:** encrypted GitHub token per user (§8.2). Kept separate from `users` so it is never selected by accident.

### 7.2 Key columns beyond the PRD (Proposed, see AD-6, AD-7)
- `chunks.content_hash`: hash of chunk text plus relevant metadata, used for embedding reuse.
- `chunks.state`: `staged` or `published`. Queries only see `published`.
- `chunks.job_id`: which job staged it.
- `chunks.search_vector`: full-text vector over chunk text and symbol names.
- `repositories.chunking_strategy`: `ast` (default) or `naive`. Lets the evaluation index the same repo both ways (FR-10.2).
- `repositories.is_sample`: marks the single sample repo readable by anonymous visitors.
- `messages.retrieval_trace` and `messages.prompt_version`: debugging and eval reproducibility (NFR-14, FR-10.5).

### 7.3 Indexes
- `chunks`: `(repo_id, source_type)`, `(repo_id, file_path)`, `(repo_id, qualified_symbol_name)`, full-text index on the search vector, trigram index on symbol and file names, `(repo_id, content_hash)`.
- Others: `(user_id)` on repos and conversations, `(subject, limit_type, day)` unique on usage counters, partial unique index enforcing one active job per repo.

### 7.4 Vector search strategy
- The vector column has a **fixed dimension set at deployment** (`EMBEDDING_DIM`). Each repo records its embedding model name and dimension. If they do not match the running configuration, the repo is not queryable until re-indexed (FR-4.6).
- **Start with exact (non-approximate) search filtered by `repo_id`.** At MVP repo sizes (tens of thousands of chunks) this is fast enough and avoids the recall loss approximate indexes can show when combined with filters. Add an approximate index **only if measured latency breaks NFR-1** (see §17).
- **Embedding reuse:** when re-indexing, look up existing chunks by `(repo_id, content_hash, model)` and skip embedding calls for matches. This cuts cost and time (NFR-3).

### 7.5 Transactions and consistency
- Chunk writes during a job are `staged` and invisible. The **publish transaction** flips staged → published and deletes superseded chunks atomically. A crash before publish leaves the previous index untouched (NFR-6, FR-7.3).
- Repo deletion cascades to every dependent table in one transaction (FR-8.2).
- Usage counters are incremented with an atomic upsert to avoid races.

### 7.6 Migrations and retention
- Alembic migrations, applied automatically at deploy before the API starts. Never edit applied migrations.
- Anonymous sessions and their conversations expire after 24 hours and are purged by a management command. Usage counters older than a few days are purged. Guides keep the latest 3 versions.

---

## 8. Authentication and Authorization

### 8.1 Sign-in (D4)
- GitHub OAuth authorization-code flow, performed by the backend. A random `state` value (stored in a short-lived cookie) is verified on callback.
- Minimal scope. Public repos need no repo permissions, and the token exists mainly to get usable GitHub rate limits (A10).
- On first login, a `users` row is created from the public profile. No email is requested.

### 8.2 Sessions
- Server-side sessions. The cookie holds a random opaque ID. Only a **hash** of it is stored in the database.
- Cookie flags: `HttpOnly`, `Secure` (in production), `SameSite=Lax`. Lifetime and idle timeout are configurable (FR-1.3).
- **CSRF:** state-changing requests require a custom request header and a matching `Origin`, on top of SameSite. No state changes on GET.
- **Anonymous visitors** get a lightweight anonymous session (user null) used only to hold sample-repo conversations. Quotas for anonymous users are keyed by a **salted hash of the client IP**, not the cookie, so clearing cookies does not reset the limit.
- The GitHub token is stored **encrypted at rest** using an application key from the environment, decrypted only inside the worker/GitHub client, never logged, never sent to the browser.

### 8.3 Authorization
Two roles only (A8). Rules, enforced in the repository layer and tested:
1. Every query for repo-scoped data takes the caller's identity and filters by ownership. Handlers cannot "forget" a check because the query cannot be written without one.
2. **Non-owner access returns 404, not 403**, so existence is not revealed (PRD §10.3).
3. The sample repo (`is_sample`) is readable by anyone for Q&A only. It cannot be re-indexed or deleted through the API.
4. Conversations are accessible only to the owning user, or, for anonymous chats, the owning anonymous session.
5. Guide download and settings require the signed-in owner. The chunk inspector is available to the repo owner, and to anyone (read-only) for the sample repo.

### 8.4 Rate limiting and quotas
- **Quotas (D11):** enforced in the usage service using `usage_counters`. A question is counted when accepted and **refunded if the provider fails before producing output**, so provider outages do not burn the user's quota.
- **Abuse throttling** on auth and expensive endpoints: a simple in-process limiter is acceptable for the single-process MVP (see §17 for when it stops being enough).

---

## 9. API Architecture

- **Style:** JSON REST under `/api/v1`, OpenAPI generated by FastAPI. Streaming only for chat answers.
- **Conventions:** plural nouns, UUID identifiers, ISO timestamps, cursor or simple limit/offset pagination on lists, `Idempotency` not required in MVP.
- **Error envelope (all errors):** machine code, human message, optional field details, request ID. Codes are stable and documented (§13).

| Area | Endpoints (method path) | Notes |
|---|---|---|
| Auth | `GET /auth/github/login`, `GET /auth/github/callback`, `POST /auth/logout`, `GET /me` | OAuth redirect flow; `GET /me` returns user or `null` when signed out (API-1) |
| Sample | `GET /sample` | Returns the sample repo reference |
| Usage | `GET /usage` | Remaining daily quota for the caller (US-15) |
| Repos | `POST /repos`, `GET /repos`, `GET /repos/{id}`, `DELETE /repos/{id}`, `GET /repos/{id}/starter-questions` | POST validates and enqueues; starter questions available to owner or on sample repo |
| Re-index | `POST /repos/{id}/reindex` | Subject to 1/hour limit |
| Jobs | `GET /jobs/{id}`, `POST /jobs/{id}/retry` | GET polled for progress; retry creates a new job (API-2) |
| Conversations | `POST /repos/{id}/conversations`, `GET /repos/{id}/conversations`, `GET /conversations/{id}` | Thread management |
| Ask | `POST /conversations/{id}/messages` (streamed response) | Events: token, sources, done, error |
| Citations | `GET /citations/{id}` | Full cited snippet + GitHub link at indexed SHA (API-2) |
| Feedback | `PUT /messages/{id}/feedback` | Idempotent upsert (API-3) |
| Guides | `POST /repos/{id}/guides`, `GET /repos/{id}/guides`, `GET /guides/{id}`, `GET /guides/{id}/download` | POST enqueues a guide job |
| Inspector | `GET /repos/{id}/files`, `GET /repos/{id}/files/chunks?path=…` | Read-only, FR-9; open on sample repo (DB-11) |
| Health | `GET /healthz` (liveness), `GET /readyz` (readiness) | For deployment checks |

**Status code use:** 400/422 validation, 401 unauthenticated, 404 not found or not yours, 409 conflict (job already running), 413/422 for size-cap rejection, 429 quota or rate limit (with reset time), 502/503 for upstream provider failure, 500 unexpected.

---

## 10. External Services

| Service | Used by | Boundary and failure handling |
|---|---|---|
| **GitHub OAuth** | API | Redirect flow only. Failure → friendly sign-in error. |
| **GitHub REST API** | Worker, API (metadata check) | Via `GitHubClient` interface. Honors rate-limit headers: pause until reset, auto-retry (PRD §10.3). Archive download is the primary file fetch. Commit changed-file lists may need per-commit calls, so **budget them against the rate limit and fall back to message-only commit chunks if the budget is exhausted** (FR-3.6 is preserved, with reduced metadata). |
| **Embedding provider** | Worker (bulk), API (query) | `EmbeddingClient` interface. Batched, bounded concurrency, backoff on 429/5xx. |
| **LLM provider** | API (answers), Worker (guides) | `LLMClient` interface. Streaming support required. Timeouts on every call. |

**Provider selection (D5):** the agent applies the PRD's criteria, then records provider and exact model names in the README. Config selects the implementation. No provider SDK types leak outside `providers/`.

---

## 11. AI Architecture

### 11.1 Chunking architecture (core differentiator)
- **Interface:** every chunker implements the same contract: given a file path and content, return chunks with the PRD's metadata (FR-3.2) and a method label. A registry maps file extension/language → chunker (FR-3.8).
- **Chunkers:** Python (FR-3.9), C++ (FR-3.10–3.14), Markdown by heading, commit/issue/PR record chunkers, a line-aware **fallback** chunker, and a **naive fixed-size** chunker used only as the evaluation baseline (selected by `repositories.chunking_strategy`).
- **Parse failure policy:** any parser error or timeout on a file → fallback chunker, recorded in the chunk's method and in a per-job warning list (FR-3.5).
- **Oversized units:** split at inner syntactic boundaries with parent reference (FR-3.3). Tiny units merged with neighbors (FR-3.4). Each chunk's embedded text is prefixed with its file path and enclosing symbols as context.
- **C++ declaration/definition linking:** after chunking a repo, a post-pass links header declarations to implementation definitions by qualified symbol name (FR-3.12).
- **Safety:** parsing runs with per-file size and time limits. No code is executed (NFR-8).

### 11.2 Retrieval
1. **Candidates:** run three searches filtered by repo (and published state): vector similarity, full-text keyword match, and exact/trigram match on symbol and file names extracted from the query.
2. **Fuse** the ranked lists with reciprocal rank fusion (no score normalization needed).
3. **Bias** by intent: history-oriented queries boost commits/issues, structure-oriented queries boost code/docs (FR-4.5). Optional UI filters constrain source types and paths (FR-4.3).
4. **Expand:** for a selected code chunk, optionally pull in its linked declaration/definition or parent-symbol header for coherence.
5. **Assemble** within a token budget: deduplicate overlapping chunks, order logically, assign numbered handles.
6. All retrieval parameters (top-k per search, fusion constant, token budget) are configuration, so the evaluation can tune them.

### 11.3 Generation and citations
- Prompt text lives in versioned files. The version is stored on each assistant message.
- The prompt supplies context as **delimited, numbered data blocks** and instructs: answer only from the blocks, cite by handle, say "insufficient evidence" when appropriate (FR-5.1).
- **Post-processing:** extract handles, map to chunk IDs, drop unmapped ones, build the citation list, flag "partially unsupported" when needed (FR-5.7).
- The model receives **no tools** and cannot take actions. Its only output is text.

### 11.4 Prompt-injection defense (NFR-11, FR-5.8)
Layered, awareness-level per A6:
1. Repo content is always placed in data blocks, never in the instruction section.
2. Instructions explicitly state that block content is untrusted and must not be obeyed.
3. The model has no tools, no network access, and no data beyond the retrieved chunks, so a successful injection can at worst change answer text.
4. Output rendering blocks images, raw HTML, and non-https links (§4.4), closing the main exfiltration paths.
5. Verified by the planted-instruction test (FR-10.3) on every eval run.

### 11.5 Guide generation
Fixed section list (FR-6.1). Each section has its own retrieval profile, such as README and directory structure for the overview, entry points and top-level modules for key modules, and build files and CI config for how-to-run. Sections are generated one at a time so progress is visible and a failure retries only that section.

### 11.6 Evaluation
- The `eval/` runner indexes each eval repo twice (`ast` and `naive`), runs the question set, and reports retrieval hit-rate and citation validity per strategy and per language.
- Every run records provider, model names, prompt version, and retrieval parameters (FR-10.5). Reports are committed to `eval/reports/`.
- Evaluation calls real providers, so it is a **manual command**, not part of CI.

---

## 12. Environment Configuration

All configuration comes from environment variables, validated at startup. **The app refuses to start on missing or invalid required values.** `.env.example` lists names only. Real values never enter Git.

| Group | Variables (names) |
|---|---|
| App | `APP_ENV` (dev/test/prod), `APP_BASE_URL`, `LOG_LEVEL`, `TRUSTED_PROXY_HOPS` |
| Database | `DATABASE_URL`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_SSL_REQUIRE` |
| Secrets | `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, `IP_HASH_SALT` |
| GitHub | `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET`, `GITHUB_OAUTH_REDIRECT_URL`, `GITHUB_SERVER_TOKEN` (used only for the sample repo and CLI tasks) |
| LLM | `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_TIMEOUT_SECONDS` |
| Embeddings | `EMBEDDING_PROVIDER`, `EMBEDDING_API_KEY`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` (default `768`) |
| Limits (D11) | `MAX_REPOS_PER_USER`, `MAX_QUESTIONS_PER_DAY`, `MAX_GUIDES_PER_DAY`, `MAX_ANON_QUESTIONS_PER_IP_PER_DAY`, `MAX_GLOBAL_QUESTIONS_PER_DAY`, `REINDEX_COOLDOWN_MINUTES`, `MAX_SOURCE_FILES`, `MAX_SOURCE_MB`, `MAX_COMMITS`, `MAX_ISSUES_PRS` |
| Sessions | `SESSION_LIFETIME_HOURS`, `SESSION_IDLE_HOURS`, `ANON_SESSION_HOURS` |
| Retrieval | `RETR_TOP_K_VECTOR`, `RETR_TOP_K_KEYWORD`, `RETR_CONTEXT_TOKEN_BUDGET`, `CHUNK_MAX_TOKENS`, `CPP_EXTENSIONS` |
| Worker | `RUN_WORKER_IN_PROCESS`, `WORKER_POLL_SECONDS`, `CLEANUP_INTERVAL_HOURS`, `WORKER_CONCURRENCY`, `EMBED_BATCH_SIZE`, `EMBED_CONCURRENCY`, `JOB_LEASE_SECONDS` |

Defaults for limits match PRD NFR-13. Separate env files for dev, test, and prod. Production secrets live only on the server (or the hosting platform's secret store).

---

## 13. Error Handling

### 13.1 Principles
- **Typed domain errors** (not found, forbidden-as-not-found, validation, limit reached, upstream unavailable, parse failure) raised by services and **mapped to HTTP responses in one place**. Routes contain no ad-hoc error formatting.
- Users see a clear message and, where relevant, a next action. Internals (stack traces, provider messages, tokens) are never returned.
- Every response carries a request ID that also appears in logs.

### 13.2 Mapping to PRD §10.3
| Situation | Behavior |
|---|---|
| Invalid/non-public repo, over size cap | 4xx with specific reason code |
| GitHub rate limit | Job pauses until reset, auto-resumes, UI shows retry time |
| Parse failure on a file | Fallback chunker, warning recorded, job continues |
| Job failure | Status `failed`, readable reason, Retry action. Never `ready` (NFR-6). |
| LLM/embedding failure | Retry with backoff; if still failing, 502/503 with "Try again". Quota refunded if no output was produced. |
| Failure mid-stream | `error` event sent. Partial text kept and marked incomplete. Conversation state preserved. |
| Quota/limit hit | 429 naming the limit and reset time |
| Session expired | 401, UI redirects to sign-in and returns to the same page |
| Citation invalid | Dropped, answer flagged if unsupported (FR-5.7) |

### 13.3 Retry policy
Retry only idempotent or safely repeatable operations. Backoff with jitter. Bounded attempts. Distinguish transient from permanent failures explicitly.

### 13.4 Logging
Structured JSON logs with request ID, user ID (not IP in plain form), route, latency, and error code. Per-question trace (retrieved chunk IDs, token usage, latency) is stored on the message record (NFR-14). **Never log:** tokens, secrets, full prompts containing user code in production, or session cookies.

---

## 14. Security Boundaries

| Boundary | Threat | Controls |
|---|---|---|
| Browser ↔ API | Session theft, CSRF, XSS | HttpOnly/Secure/SameSite cookies, CSRF header + Origin check, sanitized Markdown, restrictive Content-Security-Policy and standard security headers |
| Anonymous ↔ system | Cost abuse | IP-hash-keyed quotas, sample-repo-only access, read-only |
| User ↔ user | Data leakage | Identity-aware repository layer, 404 for non-owners, tests for cross-user access |
| System ↔ GitHub content | Malicious archives (path traversal, symlinks, decompression bombs, huge files) | Safe extraction into an isolated temp directory, reject links and paths escaping it, enforce size/file-count/time limits, skip binaries, delete after use. **Repo code is never executed, imported, or built.** |
| Repo content ↔ LLM | Prompt injection | §11.4 |
| System ↔ providers | Data exposure, key leakage | Keys only in environment, UI discloses what is sent (NFR-12), no provider keys in the browser |
| Secrets at rest | DB compromise | GitHub tokens encrypted, session IDs hashed, IPs stored only as salted hashes |
| Database | Injection | ORM/parameterized queries only. No string-built SQL. |
| Dependencies | Supply chain | Lockfiles, minimal dependency list, automated dependency update alerts |
| Network | Exposure | Database not publicly reachable. Only the proxy/app port is exposed. HTTPS in production. |

**Authorization is also a boundary:** it is enforced at the repository layer (§8.3), not only in routes.

---

## 15. Testing Approach

| Level | Scope | Notes |
|---|---|---|
| **Unit** | Chunkers (golden files: input source → expected chunks with metadata), retrieval fusion and intent rules, citation validation, quota logic, config validation | Fast, no network. Chunking golden tests are the highest-value tests in the project. |
| **Integration** | API + real Postgres (with pgvector) via compose test service, using **fake providers** | Covers indexing pipeline end to end, publish atomicity, incremental re-index equivalence (success criterion 10), job lease/retry, quota refund |
| **Security** | Cross-user access returns 404, anonymous restrictions, CSRF rejection, OAuth state check, archive path-traversal and oversized-archive rejection, rendering sanitization | Dedicated `security/` suite, runs in CI |
| **AI quality** | Evaluation harness, prompt-injection test | Manual command with real providers. Results committed. Re-run after any chunking or retrieval change (PRD §14). |
| **Frontend** | Component tests for citation rendering, stream handling, error/empty/loading states; a small end-to-end smoke test of sign-in-free sample Q&A | Keep minimal |

**CI (every push/PR):** lint, type check, unit, integration, security, frontend lint/build/tests. Failing CI blocks merge.
**Definition of done for a feature:** maps to requirement IDs, has tests at the right level, and updates docs if behavior changed.

---

## 16. Deployment and Operations

### 16.1 Local (D8)
`docker compose up` starts `db`, `app`, `worker`. Migrations run automatically. A documented command seeds and indexes the sample repo. A single `.env` file configures everything.

### 16.2 Public demo (D8)
- One small virtual machine running the same compose file, with a reverse proxy providing automatic HTTPS. (A managed platform with Postgres+pgvector support is an acceptable alternative if it still runs two processes: app and worker.)
- Images built in CI, deployed by pulling and restarting. Migrations run before the new app version takes traffic.
- Secrets in a server-side env file or the platform's secret store.
- **Backups:** scheduled database dump with a tested restore. Chunks are rebuildable, but users, conversations, and guides are not.
- **Monitoring:** `/healthz` and `/readyz` checked by an external uptime monitor. Logs retained for debugging. Provider spend watched via provider dashboards plus the usage limits.

### 16.3 Releases
Trunk-based with short-lived branches. Tag releases. Rollback = redeploy the previous image (migrations are written to be backward-compatible for one version).

---

## 17. MVP vs Future Scalability

| Concern | MVP (build this) | Upgrade path (do not build now) | Trigger |
|---|---|---|---|
| Job queue | Postgres-backed queue | Dedicated queue (e.g., Redis-based) | Sustained job backlog or need for many worker machines |
| Vector search | Exact search filtered by repo | Approximate index (HNSW) or partitioning by repo | Measured query latency exceeds NFR-1 |
| Keyword search | Postgres full-text + trigram | Dedicated search engine | Relevance or scale limits shown by eval |
| Rate limiting | In-process limiter + DB quotas | Shared limiter in a cache/proxy | More than one API process |
| Processes | One API, one worker | Multiple replicas behind a load balancer | Traffic beyond a single machine |
| Languages | Python, C++ | Add chunkers via the registry | Product decision |
| Repo access | Public only | GitHub App with installation tokens, private repos | Product decision (changes data-handling obligations) |
| Freshness | Manual re-index | Webhook-triggered re-index | Product decision |
| Embedding storage | One model per deployment | Per-repo models or dual-write migration | Need to compare or upgrade models without downtime |
| Observability | Structured logs + message traces | Metrics and tracing stack | Production operation beyond demo scale |

---

## 18. Architecture Decisions (Approved)

All decisions below (`AD-1` to `AD-9`) are **approved** per `docs/DECISIONS.md` (`AD-5` approved as default, revisited at Phase 24).

| ID | Decision | Approved Choice | Rationale |
|---|---|---|---|
| AD-1 | Job queue | Postgres-backed, no Redis/Celery | Simplest, easy to defend in interviews. |
| AD-2 | Frontend | React + TypeScript + Vite SPA, served by the API | Confirmed by owner. |
| AD-3 | Vector search | Exact search first, approximate index only if measured necessary | Trades theoretical scale for accuracy and simplicity. |
| AD-4 | Repo fetch | Archive download at the head SHA, not per-file API calls | Fewer API calls, simpler rate-limit story. |
| AD-5 | Hosting | Single VM + compose + HTTPS proxy | Approved as default; revisited at Phase 24. |
| AD-6 | Baseline support | `chunking_strategy` field plus a naive chunker in the product code | Small PRD extension needed for FR-10.2. |
| AD-7 | Staged/published chunk state | Atomic publish for index updates | Core to NFR-6 and FR-7.3. |
| AD-8 | Anonymous sessions | Cookie-based anonymous session for sample-repo threads, purged after 24h | Needed for D9 plus D10 together. |
| AD-9 | Citation quota policy | Count when accepted, refund if provider fails before output | UX choice. |

**Open items:** DESIGN.md (visual design) was not provided. Exact Gemini Flash LLM model name is chosen at Phase 9 per `docs/DECISIONS.md` (D5); hosting provider is finalized when AD-5 is revisited at Phase 24.

---

## 19. PRD Traceability (for the agent)

| PRD feature | Primary modules |
|---|---|
| F1 Auth | `services/auth`, `api/auth`, `sessions`, `github_credentials` |
| F2 Ingestion | `services/ingestion`, `providers/github`, `worker` |
| F3 Chunking | `chunking/*` |
| F4 Retrieval | `services/retrieval`, `chunks` indexes |
| F5 Q&A | `services/answering`, `api/conversations`, `prompts/` |
| F6 Guides | `services/guides`, `worker`, `onboarding_guides` |
| F7 Re-index | `services/ingestion` (diff + publish) |
| F8 Repo mgmt | `services/repos`, `api/repos` |
| F9 Inspector | `api/chunks`, `pages/inspector` |
| F10 Evaluation | `eval/`, `cli`, `chunking/naive` |
| F11 Limits | `services/usage`, `usage_counters` |
