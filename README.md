# Codebase-Aware Onboarding Assistant

Ask natural-language questions about a public GitHub repository and get answers grounded in AST-aware code chunks, hybrid retrieval, and verified citations.

> **Status:** Phases 1–9 (Lean 2-Day Scope) complete — Postgres + pgvector schema, secure GitHub tarball ingestion, Python/Markdown AST & naive chunking, batched Gemini embedding + atomic publish, hybrid retrieval (`vector` + `FTS` + `pg_trgm` + RRF), AST-vs-naive evaluation harness (Milestone M2), and CLI Q&A with citation validation and prompt-injection defense. Auth/HTTP chat UI and C++ chunking follow in Phases 10+.

---

## Architecture Overview

- **Backend:** Python + FastAPI monolith (`api -> services -> repositories`, `providers` behind interfaces, pure `chunking/` module, versioned plain-text `prompts/`).
- **Database:** PostgreSQL 16+ with `pgvector` and `pg_trgm` (one database for relational data, vectors, full-text search, and background jobs).
- **Providers (D5):** Google Gemini API (`gemini-embedding-001` at `EMBEDDING_DIM=768`, `gemini-3.8-flash` configurable via `LLM_MODEL`) behind `EmbeddingClient` and `LLMClient` interfaces, with deterministic offline fakes (`FakeEmbeddingClient`, `FakeLLMClient`, `FakeGitHubClient`).

### Folder Map

```text
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI factory, request-ID middleware, error handlers
│   │   ├── api/             # HTTP routes (/healthz, /readyz)
│   │   ├── core/            # Startup config, domain errors, JSON logging, request context
│   │   ├── db/              # Database session & Alembic migrations
│   │   ├── models/          # ORM models (User, Repository, Job, Chunk)
│   │   ├── schemas/         # Pydantic schemas
│   │   ├── repositories/    # Identity-aware DB queries & atomic chunk publishing
│   │   ├── services/        # ingestion/, retrieval/, answering/
│   │   ├── chunking/        # Pure AST (tree-sitter), Markdown, fallback & naive chunkers
│   │   ├── providers/       # LLM, embeddings, GitHub interfaces, Gemini/HTTP & fakes
│   │   ├── prompts/         # Versioned plain-text prompt templates (answer_v1)
│   │   ├── worker/          # Background job runner
│   │   └── cli/             # Management CLI (index-repo, run-eval, ask)
│   └── tests/               # unit/, integration/, security/, fixtures/
├── frontend/src/            # React + TypeScript + Vite SPA (Phases 14–16)
├── eval/                    # Question sets, injection fixtures, eval reports
├── docs/                    # PRD, ARCHITECTURE, DATABASE, API, DECISIONS, LEARNING_PATH, phases/
├── docker-compose.yml       # Postgres+pgvector, app, and worker
└── .env.example             # Environment variable names (no secrets)
```

---

## Local Setup & CLI Usage

1. Copy `.env.example` to `.env` and fill at least `APP_ENV=dev`, `APP_BASE_URL=http://localhost:8000`, `DATABASE_URL=postgresql://rag:rag_dev_password@localhost:5433/rag`, `EMBEDDING_API_KEY`, and optionally `LLM_API_KEY` + `LLM_MODEL=gemini-3.8-flash` (do not commit `.env`).
2. Start Postgres + pgvector and apply migrations:
   ```powershell
   docker compose up -d db
   cd backend
   python -m alembic upgrade head
   ```
3. Run the offline + Postgres test suite:
   ```powershell
   python -m pytest tests -v
   ```
4. Index a public repo, run the AST-vs-naive evaluation, and ask cited questions from CLI:
   ```powershell
   cd backend
   python -m app.cli index-repo https://github.com/pallets/itsdangerous --sample
   python -m app.cli run-eval https://github.com/pallets/itsdangerous --questions ../eval/questions/pallets_itsdangerous.json
   python -m app.cli ask https://github.com/pallets/itsdangerous "How does TimestampSigner.unsign enforce max_age?" --fake-llm
   ```

---

## Design Decisions & Evaluation

- **Why AST-aware chunking:** Splitting by fixed token windows cuts functions and classes mid-logic. Tree-sitter Python AST chunking keeps methods/functions intact with file + symbol headers (`qualified_symbol_name`), merges tiny adjacent top-level units, and falls back explicitly (with recorded warnings) on syntax errors.
- **Why hybrid retrieval:** Pure vector search misses exact identifiers (`Signer.derive_key`), while pure keyword search misses conceptual wording. Combining exact `pgvector` cosine search, Postgres `simple` FTS (with adjacent-phrase matching for `snake_case`), and `pg_trgm` symbol matching via Reciprocal Rank Fusion (`rrf_k=60`) handles both without cross-channel score normalization.
- **Why one PostgreSQL database:** Storing relational state, `pgvector` embeddings (`768` dims), FTS, and job tracking in one transactional DB guarantees atomic chunk publishing (`staged` → `published` + repo `ready` in one transaction).
- **Other approved decisions:** Tracked in [docs/DECISIONS.md](docs/DECISIONS.md).

### Milestone M2 Evaluation Results (`pallets/itsdangerous`)

Measured by `python -m app.cli run-eval https://github.com/pallets/itsdangerous --questions ../eval/questions/pallets_itsdangerous.json` (15 questions, `gemini-embedding-001` at `dim=768`, `CHUNK_MAX_TOKENS=512`, `top_k_vector=20`, `top_k_keyword=20`, `top_k_symbol=20`, `budget=6000`, `rrf_k=60`, commit `672971d66a2ef9f85151e53283113f33d642dabd`; report in [eval/reports/pallets_itsdangerous_ast_vs_naive.md](eval/reports/pallets_itsdangerous_ast_vs_naive.md)):

| Metric | AST-aware | Naive baseline | Delta |
|---|---|---|---|
| File hit-rate | 100.0% | 100.0% | +0.0% |
| Symbol hit-rate | 100.0% | 100.0% | +0.0% |
| Any hit-rate | 100.0% | 100.0% | +0.0% |

### Known Limitations & Tradeoffs

- **Tie at 100% on `pallets/itsdangerous`:** Because `pallets/itsdangerous` is compact (`208` AST chunks / `87` naive chunks) and the retrieval budget (`6000` tokens, `top_k=20` per channel) pulls a large fraction of the small matching module into context, both AST and naive achieve 100% hit-rate here. Separating AST vs. naive quality requires either a larger multi-module codebase (e.g., `eval/questions/psf_requests.json`) or tighter `top_k` / token budgets where fixed windows split function bodies from their signatures.
- **Lean 2-Day Scope boundaries:** OAuth login, CSRF/HTTP endpoints, rate-limit quotas, React UI, and C++ chunking remain unbuilt until Phases 10+.
- **Gemini Free Tier throughput:** Free-tier `gemini-embedding-001` is capped at 30,000 TPM and a daily quota, so large repositories require longer pacing or a Tier-1/billing-enabled key.
