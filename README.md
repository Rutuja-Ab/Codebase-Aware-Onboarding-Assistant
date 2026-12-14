# CodeTrace — Codebase-Aware Onboarding Assistant

Ask natural-language questions about public GitHub repositories and get grounded, streaming answers backed by AST-aware code chunks (Python & C++), hybrid retrieval, verified source citations, onboarding guides, and a Chunk Inspector UI.

> **Status:** MVP feature implementation (Phases 1–21 & 23), **CodeTrace v1.2** React/TypeScript UI, Python & C++ AST-vs-naive evaluations (`pallets/itsdangerous` & `Tessil/ordered-map`), worker polling & stale-job recovery, and multi-stage Docker packaging are complete and verified. Live `eval-quality` (requiring >20 LLM calls vs. Free Tier's `20/day` limit on `gemini-3.8-flash`) and Phase 24 live hosting/backups/restore drill remain pending quota/billing and owner deployment.

---

## Architecture Overview

- **Backend:** Python 3.12+ + FastAPI monolith (`api -> services -> repositories`, `providers` behind interfaces, pure `chunking/` module, versioned plain-text `prompts/`).
- **Frontend:** React 18 + TypeScript + Vite SPA (`CodeTrace v1.2` design system in [docs/DESIGN.md](docs/DESIGN.md), dark/light themes, tokenized code blocks, split source drawer, SSE streaming Q&A, onboarding guides, Chunk Inspector, and settings).
- **Database:** PostgreSQL 16+ with `pgvector` and `pg_trgm` — one transactional database for users/sessions/OAuth tokens, repositories, background jobs, published/staged chunks (`768`-dim embeddings + FTS + trigram indexes), conversations, citations, guides, and quota/usage counters.
- **Worker:** Separate background worker process (`python -m app.worker`) polling queued indexing/re-index jobs with lease renewal and stale-running job recovery on startup.
- **Providers (D5):** Google Gemini API (`gemini-embedding-001` at `EMBEDDING_DIM=768`, `gemini-3.8-flash` via `LLM_MODEL`) behind `EmbeddingClient` and `LLMClient` interfaces, paired with deterministic offline fakes (`FakeEmbeddingClient`, `FakeLLMClient`, `FakeGitHubClient`, `FakeGitHubOAuthClient`).

### Folder Map

```text
├── backend/
│   ├── Dockerfile           # Multi-stage build: Node 22 builds frontend/dist + Python 3.12 backend
│   ├── alembic.ini          # Alembic migration config (app/db/migrations)
│   └── app/
│       ├── main.py          # FastAPI factory, security/CSRF/throttle/request-ID middleware, SPA serving
│       ├── api/             # HTTP routes (/healthz, /readyz, /api/v1/{auth,repos,conversations,guides,jobs,usage})
│       ├── core/            # Config, domain errors, Fernet token crypto, CSRF, rate limits, JSON logging
│       ├── db/              # SQLAlchemy engine/session, readiness checks, Alembic migrations
│       ├── models/          # ORM models (User, Session, GitHubCredential, Repository, Job, Chunk, Conversation, Message, Citation, Guide, UsageCounter)
│       ├── schemas/         # Pydantic request/response schemas (source for OpenAPI -> frontend schema.ts)
│       ├── repositories/    # Identity-aware DB queries, atomic chunk publish, quota upserts, cleanup/recovery
│       ├── services/        # ingestion/, retrieval/, answering/, auth/, repos/, guides/, usage/
│       ├── chunking/        # Pure AST (tree-sitter Python & C++), Markdown, line fallback & naive baseline
│       ├── providers/       # Gemini HTTP, GitHub OAuth & archive/REST clients, plus offline fakes
│       ├── prompts/         # Plain-text prompt templates (answer_v1, guide_v1)
│       ├── worker/          # Background job runner, lease/retry lifecycle, and polling worker entrypoint
│       └── cli/             # Management CLI (index-repo, run-eval, eval-quality, ask, seed-sample, cleanup)
├── frontend/
│   └── src/
│       ├── api/             # Generated OpenAPI types (schema.ts) + typed fetch/SSE client
│       ├── components/      # TopBar layout, CodeBlock, SourceViewer, MarkdownWithCitations, Toast, States
│       ├── hooks/           # Sample/owner repository resolution hooks
│       ├── lib/             # Theme provider & formatting helpers
│       └── pages/           # Landing, Repositories, AddRepository, Progress, Workspace, Guide, Inspector, Settings, Error
├── eval/                    # Question sets (Python & C++), injection fixtures, JSON/MD eval reports
├── docs/                    # PRD, ARCHITECTURE, DATABASE, API, DESIGN, DECISIONS, LEARNING_PATH, phases/
├── docker-compose.yml       # Postgres+pgvector (port 5433 -> 5432), app (8000), worker
└── .env.example             # Environment variable names only (no secrets)
```

---

## Local Setup in One Flow

1. **Create `.env` from `.env.example`:**
   Fill `APP_ENV=dev`, `APP_BASE_URL=http://localhost:8000`, `DATABASE_URL=postgresql://rag:rag_dev_password@localhost:5433/rag`, `EMBEDDING_API_KEY`, `LLM_API_KEY`, `LLM_MODEL=gemini-3.8-flash`, local crypto keys (`SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, `IP_HASH_SALT`), and (for GitHub sign-in) `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET`, `GITHUB_OAUTH_REDIRECT_URL=http://localhost:8000/api/v1/auth/github/callback`. Never commit `.env`.

2. **Start PostgreSQL (`pgvector`) and apply migrations:**
   ```powershell
   docker compose up -d db
   cd backend
   python -m alembic upgrade head
   ```

3. **Seed the public sample repository (for anonymous `/try` demo & inspector):**
   ```powershell
   cd backend
   python -m app.cli seed-sample https://github.com/pallets/itsdangerous
   ```

4. **Build the frontend & start the app + worker:**
   ```powershell
   cd frontend
   npm ci
   npm run build

   # Terminal 1 (API + compiled SPA on http://localhost:8000)
   cd ..\backend
   python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000

   # Terminal 2 (Background indexing worker)
   cd ..\backend
   python -m app.worker
   ```
   Or run the full containerized stack (`db` + multi-stage `app` + `worker`):
   ```powershell
   docker compose up -d --build
   docker compose exec app python -m alembic upgrade head
   docker compose exec app python -m app.cli seed-sample https://github.com/pallets/itsdangerous
   ```

5. **Run verification suites (offline + Postgres):**
   ```powershell
   cd backend
   python -m pytest tests -v

   cd ..\frontend
   npm run typecheck
   npm run lint
   npm run test
   ```

### Management CLI Quick Reference (`cd backend`)

- `python -m app.cli seed-sample <github_url> [--enqueue-only] [--replace]`
- `python -m app.cli index-repo <github_url> [--strategy ast|naive] [--sample]`
- `python -m app.cli run-eval <github_url> --questions <json_path> [--out-dir ../eval/reports]`
- `python -m app.cli eval-quality --spec ../eval/questions/pallets_itsdangerous.json:10 --spec ../eval/questions/tessil_ordered_map.json:10`
- `python -m app.cli ask <github_url> "<question>" [--strategy ast|naive] [--fake-llm]`
- `python -m app.cli cleanup [--usage-days 7] [--job-days 30] [--staged-grace-hours 1]`

---

## Key Design Decisions

- **AST-aware chunking (`tree-sitter` Python & C++):** Preserves function/method/class/struct/template/namespace boundaries with `qualified_symbol_name` headers, merges undersized sibling declarations, extracts docstrings/comments cleanly, links C++ header/source names via qualified symbol normalization, and records explicit parser fallback warnings rather than failing silently.
- **Hybrid retrieval (`vector` + `FTS` + `pg_trgm` + RRF):** Combines semantic similarity (`pgvector` cosine distance), lexical exact/phrase matching (Postgres `simple` tsvector), and symbol/path similarity (`pg_trgm`) fused via Reciprocal Rank Fusion (`rrf_k=60`) so exact identifiers (`TimestampSigner.unsign`) and natural-language queries reinforce each other without fragile score calibration.
- **One transactional Postgres database:** Relational ownership records, `pgvector` embeddings (`768` dims), full-text indexes, and worker job leases live together so chunk publishing transitions (`staged` -> `published` chunks + repo `ready` SHA) commit atomically inside a savepoint without leaving partial indexes visible.
- **Untrusted repository defense:** GitHub tarballs undergo strict path-traversal, symlink/hardlink, extension, file-count, and uncompressed-size validation; indexed text is passed strictly inside delimited prompt blocks to an LLM with zero tools, rendered through DOMPurify + safe Markdown rules, and every `[n]` citation handle is server-verified against retrieved chunks before persistence or display.
- **Decision log:** See [docs/DECISIONS.md](docs/DECISIONS.md).

---

## Evaluation Results

| Repository | Language | Scope / Status | AST File Hit-Rate | AST Symbol Hit-Rate | Naive File Hit-Rate | Naive Symbol Hit-Rate | Report |
|---|---|---|---|---|---|---|---|
| `pallets/itsdangerous` | Python | 15 questions, commit `672971d6` (`208` AST / `87` naive chunks) — **Complete** | **100.0%** | **100.0%** | 100.0% | 100.0% | [pallets_itsdangerous_ast_vs_naive.md](eval/reports/pallets_itsdangerous_ast_vs_naive.md) |
| `Tessil/ordered-map` | C++ | 15 questions, commit `88b7a58f` (`812` AST / `179` naive chunks) — **Complete** | **100.0%** | **93.3%** | 100.0% | 0.0% | [Tessil_ordered-map_ast_vs_naive.md](eval/reports/Tessil_ordered-map_ast_vs_naive.md) |

> **Configuration:** `gemini-embedding-001` (`EMBEDDING_DIM=768`), `LLM_MODEL=gemini-3.8-flash`, `CHUNK_MAX_TOKENS=512`, `top_k_vector=20`, `top_k_keyword=20`, `top_k_symbol=20`, `RETR_CONTEXT_TOKEN_BUDGET=6000`, `rrf_k=60`.

- **Key finding (C++ `Tessil/ordered-map`):** AST-aware chunking achieved **`93.3%` symbol hit-rate vs. `0.0%` for the naive fixed-token baseline (`+93.3%` delta)** because `tree-sitter-cpp` keeps template/class/method boundaries intact with `qualified_symbol_name` headers (`tsl::ordered_map::...`), whereas naive token windows fragment C++ headers across boundaries without symbol metadata.
- **Citation validity & live injection gate (`eval-quality`):** Offline integration tests verify `eval-quality` report generation, citation handle stripping, and prompt-injection handling (`eval/injection/`). Full 20-question + 1-injection live `eval-quality` (`21` LLM calls) hit Gemini Free Tier's `20 requests/day` limit on `gemini-3.8-flash` (`generate_content_free_tier_requests`); completing it + the 20-answer owner spot-check requires either splitting into `9+9` calls after reset or using a billed key.

---

## Known Limitations & Tradeoffs

- **Gemini Free Tier daily caps (`20` LLM RPD on `gemini-3.8-flash`, project RPD on `gemini-embedding-001`):** Free-tier `gemini-3.8-flash` allows `20` `generateContent` requests/day, and `gemini-embedding-001` enforces both RPM/TPM pacing and a daily project request cap. Live multi-repo `eval-quality` (`21` calls) exceeds the single-day Free Tier LLM allowance without a Tier-1/billing key or split runs.
- **Compact-repo AST vs. naive tie on `pallets/itsdangerous`:** Because `pallets/itsdangerous` is compact and `RETR_CONTEXT_TOKEN_BUDGET=6000` with `top_k=20` per channel retrieves most of the matching file, both AST and naive score 100% on `pallets_itsdangerous.json`. Larger codebases or stricter token budgets separate AST boundary preservation from naive fixed-window cuts.
- **Frontend router dependency advisory (`react-router-dom@^6.28.0`):** `npm audit --omit=dev` flags two advisories in `react-router-dom@6.28.0` (moderate/high, patched in `v7`). Kept on `6.x` until a separate owner-approved major upgrade to `v7`.
- **Resumable failed-job staged chunks:** Failed jobs retain partial `staged` chunk progress in the DB for inspection until `cleanup` purges them, whereas hash-based embedding reuse (`get_published_embeddings_by_hash`) intentionally reads only `published` chunks so unvalidated embeddings never leak into another job.
- **Production operations pending Phase 24:** Public HTTPS reverse proxy, scheduled cron execution of `python -m app.cli cleanup`, off-host encrypted Postgres backups with a verified restore drill, and external `/healthz` + `/readyz` uptime alerts are left for Phase 24 deployment.
