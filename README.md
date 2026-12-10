# Codebase-Aware Onboarding Assistant

Ask natural-language questions about a public GitHub repository and get answers grounded in AST-aware code chunks, hybrid retrieval, and verified citations.

> **Status:** Phase 1 lean scaffold complete (monorepo layout, startup config validation, structured logging, error envelope, `/healthz` and `/readyz`, Docker Compose with Postgres + pgvector). Evaluation results and full features will be added in later phases.

---

## Architecture Overview

- **Backend:** Python + FastAPI monolith (`api -> services -> repositories`, `providers` behind interfaces, pure `chunking/` module).
- **Database:** PostgreSQL 16+ with `pgvector` and `pg_trgm` (one database for relational data, vectors, full-text search, and background jobs).
- **Providers (D5):** Google Gemini API (`gemini-embedding-001` at `EMBEDDING_DIM=768`, Gemini Flash-class LLM chosen at Phase 9) behind `LLMClient` and `EmbeddingClient` interfaces.

### Folder Map

```text
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI factory, request-ID middleware, error handlers
│   │   ├── api/             # HTTP routes (/healthz, /readyz)
│   │   ├── core/            # Startup config, domain errors, JSON logging, request context
│   │   ├── db/              # Database session & Alembic migrations (Phase 2)
│   │   ├── models/          # ORM models (Phase 2)
│   │   ├── schemas/         # Pydantic schemas
│   │   ├── repositories/    # Identity-aware DB queries (Phase 2)
│   │   ├── services/        # Business logic (later phases)
│   │   ├── chunking/        # Pure AST & fallback chunkers (Phase 5)
│   │   ├── providers/       # LLM, embeddings, GitHub interfaces & fakes (Phase 3)
│   │   ├── prompts/         # Versioned plain-text prompt templates
│   │   ├── worker/          # Background job runner (Phase 3)
│   │   └── cli/             # Management commands
│   └── tests/               # unit/, integration/, security/, fixtures/
├── frontend/src/            # React + TypeScript + Vite SPA (Phases 14–16)
├── eval/                    # Question sets, injection fixtures, eval reports (Phase 8)
├── docs/                    # PRD, ARCHITECTURE, DATABASE, API, DECISIONS, LEARNING_PATH
├── docker-compose.yml       # Postgres+pgvector, app, and worker
└── .env.example             # Environment variable names (no secrets)
```

---

## Local Setup (Phase 1)

1. Copy `.env.example` to `.env` and set at least `APP_ENV=dev`, `APP_BASE_URL=http://localhost:8000`, and `DATABASE_URL=postgresql://rag:rag_dev_password@localhost:5432/rag` (do not commit `.env`).
2. Start Postgres + pgvector, API, and placeholder worker with Docker Compose:
   ```powershell
   docker compose up --build
   ```
   Or run tests locally from `backend/`:
   ```powershell
   cd backend
   python -m pytest
   ```
3. Check liveness and readiness:
   - `GET http://localhost:8000/healthz` → `{"status": "ok"}`
   - `GET http://localhost:8000/readyz` → `{"status": "ok"}`

---

## Design Decisions & Evaluation

- Key approved decisions are tracked in [docs/DECISIONS.md](docs/DECISIONS.md).
- Evaluation results (AST-aware vs. naive fixed-size baseline) will be recorded here in Phase 8.
- **Known limitations and tradeoffs:** Placeholder until ingestion, chunking, retrieval, and evaluation phases are built (see [docs/PRD.md](docs/PRD.md) §11.2).
