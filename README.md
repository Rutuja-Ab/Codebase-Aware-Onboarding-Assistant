# CodeTrace

Ask how any public codebase works, and get streamed answers that cite their sources. CodeTrace indexes a public GitHub repository, splits Python and C++ code into logical units (functions, classes, methods, structs) with `tree-sitter` instead of arbitrary character windows, and answers questions with server-validated citations you can open and inspect.

[Live Demo](https://codetrace-n8nc.onrender.com) · [Architecture](#architecture) · [Evaluation](#evaluation) · [Quick Start](#quick-start) · [Known Limitations](#known-limitations)

> **Project status:** Deployed live on Render + Neon (`https://codetrace-n8nc.onrender.com`) with `/healthz`, `/readyz`, seeded `/sample` Q&A/SSE streaming, Chunk Inspector, 6-section guide generation, `20/20` mechanical citation validity & `PASS` on live prompt-injection (`17/20` manual claim-to-citation spot-check in [`eval/reports/quality_gate_answers.md`](eval/reports/quality_gate_answers.md)). **Free hosting: the first load may take about a minute** while Render wakes from idle spin-down. Interactive Chrome accessibility audit (`L6–L9`), fresh-machine clone verification (`A1`), and a 60–90s recorded walkthrough remain on the [Roadmap](#roadmap).

---

## Results at a Glance

Numbers come from committed evaluation reports in [`eval/reports/`](eval/reports) (`gemini-embedding-001` at `768` dims, `CHUNK_MAX_TOKENS=512`, `top_k=20` per channel, `rrf_k=60`).

| Measure | Result |
|---|---|
| Retrieval line-span overlap, AST vs. naive (`pallets/itsdangerous`, Python, `672971d`) | `15/15 (100.0%)` vs. `15/15 (100.0%)` at `6,000` tokens (`100.0%` vs. `81.3%` line cov); **`14/15 (93.3%)` vs. `10/15 (66.7%)`** at `1,000` tokens |
| Retrieval line-span overlap, AST vs. naive (`Tessil/ordered-map`, C++, `88b7a58`) | **`15/15 (100.0%)` vs. `11/15 (73.3%)`** at `6,000` tokens; **`15/15 (100.0%)` vs. `2/15 (13.3%)`** at `1,000` tokens |
| Live citation validity & prompt-injection (`H7`, `I1`) | **`20/20` (`100.0%`)** valid citation handles (`0` dropped, `gemini-3-flash-preview`), **`PASS`** on `eval/injection` ([`quality_gate_answers.md`](eval/reports/quality_gate_answers.md)); **`17/20` (`85.0%`)** passed manual claim-to-citation verification (`3` failed in `pallets/itsdangerous`: `q01`, `q07`, `q10`) |
| Live SSE streaming (`N1`) & guides (`O1`) | `5/5` SSE streams (`H1`–`H4`, incl. follow-up & `"Insufficient evidence"`) **median TTFT `4.29s`, p95 `6.38s`** (`gemini-3-flash-preview`); 6-section `pallets/itsdangerous` guide generated **`38` cited sources** in `24.57s` |
| Automated tests & static checks | `169` backend tests (`92` unit, `27` security, `50` Postgres integration), `14` frontend tests, Ruff (`0`), mypy strict (`0`), TypeScript (`0`), ESLint (`0`), `npm audit --omit=dev` (`0` vulnerabilities) |
| API contract | `30` HTTP operations across `25` routes matching [`docs/API.md`](docs/API.md) |

**Read this honestly:** On a compact Python repository (`pallets/itsdangerous`) with a generous `6,000`-token budget, both AST and fixed-size chunking retrieve enough overlapping windows to tie (`15/15`); the difference shows up in mean target line coverage (`100.0%` vs. `81.3%`), tight context budgets (`1,000` tokens: `14/15` vs. `10/15`), and multi-overload C++ code (`Tessil/ordered-map`).

---

## What It Does

* **Indexes public GitHub repositories** from their verified `head_sha` source archives (code and Markdown documentation).
* **AST-aware chunking (`tree-sitter`)** for Python and C++, preserving function/class/method/struct boundaries, prepending file/scope context headers, and falling back to line-aware overlap with explicit recorded warnings when parsing fails.
* **Hybrid retrieval:** exact cosine vector search (`pgvector`), Postgres `"simple"` full-text search (`tsvector`), and identifier/path trigram similarity (`pg_trgm`), combined via Reciprocal Rank Fusion (`rrf_k=60`) plus C++ `.hpp`/`.cpp` symbol linking.
* **Cited, streamed Q&A over SSE:** every `[n]` marker is checked server-side against retrieved chunks before persistence, invalid handles are dropped, and `"Insufficient evidence..."` is an explicit, tested outcome.
* **Onboarding guides, incremental re-index, and Chunk Inspector:** generates cited multi-section guides with Markdown download, reuses unchanged embeddings by `content_hash` on re-index, and lets visitors inspect AST vs. fallback splits per file.
* **GitHub OAuth, rate limits, and anonymous demo:** sign in with GitHub (`prompt=select_account`) to add repositories, or try the pre-indexed public sample repository anonymously under per-IP quotas.

*(GitHub commit history and issue/PR ingestion are modeled in schema/retrieval intent rules but not yet fetched by the GitHub client — see [Roadmap](#roadmap).)*

---

## Why This Exists

New contributors spend hours hunting through unfamiliar files to understand where responsibilities live and why code behaves the way it does. Generic "chat with your repo" splitters slice source code at fixed character counts, cutting functions mid-body without symbol names and returning plausible but unverified answers. CodeTrace pairs structure-aware AST boundaries with hybrid identifier search and strict server-side citation checks.

---

## Architecture

```text
  [Browser: React 18 + TypeScript SPA]
        │  HTTPS / same-origin cookies, CSRF header, SSE token stream
        ▼
  [FastAPI App (`app.main:create_app`)] ──► Gemini LLM (`gemini-3.8-flash`)
        │                                     (streamed answers, zero tools)
        ▼
  [PostgreSQL 16 + `pgvector` + `pg_trgm`]
        ▲  (users, hashed sessions, jobs queue, staged/published chunks, citations)
        │  claims queued jobs via `FOR UPDATE SKIP LOCKED` + 300s leases
  [Worker (`python -m app.worker`)] ──► GitHub API (metadata & source tarball)
                                    ──► Gemini Embeddings (`gemini-embedding-001`, 768d)
```

Modular monolith: one Python codebase running as an API process and a background worker, one PostgreSQL database, and one static SPA served directly by FastAPI in production. No Redis, Celery, Kafka, Elasticsearch, or external vector database. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/DATABASE.md`](docs/DATABASE.md), and [`docs/API.md`](docs/API.md).

---

## Key Design Decisions

| Decision | Why | Alternative Rejected |
|---|---|---|
| AST-aware chunks (`tree-sitter`) | Keeps logical units, parent scope, and symbol names intact | Fixed-size character windows |
| Hybrid retrieval + RRF (`k=60`) | Exact symbols need lexical/trigram matching; natural queries need semantics; rank fusion avoids score calibration | Vector search only |
| Exact `pgvector` cosine search | Clean recall with `repo_id` / `source_type` / `path_prefix` filters at MVP repo sizes | Approximate HNSW index upfront |
| Staged → atomic publish transaction | Concurrent readers keep querying old `published` chunks via Postgres MVCC; failed jobs never leak half-built indexes | In-place chunk updates |
| Postgres job queue (`SKIP LOCKED`) | Eliminates Redis/Celery while giving atomic claims, leases, and crash recovery | Redis + Celery |
| Opaque hashed sessions (`HttpOnly`) | Instant server-side revocation; DB leaks expose only SHA-256 hashes | JWT in `localStorage` |
| Citation snapshots on messages | Old answers remain inspectable even after re-indexing deletes old chunks | Foreign key to mutable chunks only |
| `fetch` `POST` SSE streaming | One-way server-to-client streaming with JSON body, CSRF headers, and `AbortController` | `EventSource` (`GET`-only) or WebSocket |

---

## How Chunking Works

Given a two-function Python file (`signer.py`, evaluated at `max_tokens=20` for illustration):

```python
def sign(secret, val):
    return val + secret[:4]

def verify(tok):
    return tok.strip()
```

* **Fixed-size baseline (`chunk_naive_fixed`):** Slices raw 80-character windows with no symbol metadata—cutting `verify` right after `return ` mid-statement:
  * Chunk `0` (`symbol_name=None`, lines `1–5`): `"def sign(secret, val):\n    return val + secret[:4]\n\ndef verify(tok):\n    return "`
* **AST-aware chunker (`chunk_python`):** Emits two intact functions, each carrying its file header, symbol name, kind, and exact line bounds:
  * Chunk `0` (`symbol_name="sign"`, `symbol_kind="function"`, lines `1–2`): `"# file: signer.py\ndef sign(secret, val):\n    return val + secret[:4]"`
  * Chunk `1` (`symbol_name="verify"`, `symbol_kind="function"`, lines `4–5`): `"# file: signer.py\ndef verify(tok):\n    return tok.strip()"`

Oversized Python classes split into a class preamble plus per-method chunks (`parent_symbol=ClassName`), oversized functions split at inner statement blocks, parse errors fall back to 3-line-overlapping line chunks with a recorded `ChunkWarning`, and C++ normalizes `Namespace::Class::method` names across `.hpp` headers and `.cpp` sources.

---

## Evaluation

* **Setup:** `15` questions on `pallets/itsdangerous` (Python, commit `672971d66a2ef9f85151e53283113f33d642dabd`, `208` AST / `87` naive chunks) and `15` questions on `Tessil/ordered-map` (C++, commit `88b7a58f5e9be7f87998bbcbdd3865023738ef92`, `812` AST / `179` naive chunks), author-written, same commit and models (`gemini-embedding-001`, `768` dims, `CHUNK_MAX_TOKENS=512`, `top_k=20`, `rrf_k=60`).
* **Reproduce:** `cd backend && python -m app.cli run-eval <github_url> --questions <json_path>`
* **Metrics:** Strategy-agnostic ground-truth **line-span overlap** (`expected_spans`), **single-chunk intactness**, **mean target line coverage**, plus language-aware symbol and file hit-rates.

### Context Budget Sweep (`1,000` → `6,000` tokens)

| Repository | Budget (tokens) | AST Span Overlap | Naive Span Overlap | AST Intact (1 chunk) | Naive Intact (1 chunk) | AST Mean Line Cov | Naive Mean Line Cov |
|---|---|---|---|---|---|---|---|
| `pallets/itsdangerous` (Python) | `1,000` | **14/15 (93.3%)** | 10/15 (66.7%) | **13/15 (86.7%)** | 9/15 (60.0%) | **84.6%** | 59.7% |
| `pallets/itsdangerous` (Python) | `2,000` | 15/15 (100.0%) | 15/15 (100.0%) | **15/15 (100.0%)** | 13/15 (86.7%) | **94.8%** | 78.5% |
| `pallets/itsdangerous` (Python) | `4,000` | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | **100.0%** | 81.3% |
| `pallets/itsdangerous` (Python) | `6,000` | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | **100.0%** | 81.3% |
| `Tessil/ordered-map` (C++) | `1,000` | **15/15 (100.0%)** | 2/15 (13.3%) | **7/15 (46.7%)** | 0/15 (0.0%) | **79.1%** | 9.4% |
| `Tessil/ordered-map` (C++) | `2,000` | **15/15 (100.0%)** | 6/15 (40.0%) | **7/15 (46.7%)** | 3/15 (20.0%) | **80.8%** | 31.3% |
| `Tessil/ordered-map` (C++) | `4,000` | **15/15 (100.0%)** | 10/15 (66.7%) | **7/15 (46.7%)** | 5/15 (33.3%) | **81.5%** | 52.2% |
| `Tessil/ordered-map` (C++) | `6,000` | **15/15 (100.0%)** | 11/15 (73.3%) | **7/15 (46.7%)** | 6/15 (40.0%) | **81.8%** | 58.8% |

* **Reports:** [`pallets_itsdangerous_ast_vs_naive.md`](eval/reports/pallets_itsdangerous_ast_vs_naive.md) · [`Tessil_ordered-map_ast_vs_naive.md`](eval/reports/Tessil_ordered-map_ast_vs_naive.md) · [`quality_gate_answers.md`](eval/reports/quality_gate_answers.md)
* **Answer quality, streaming TTFT & live injection check (`H1`–`H4`, `H7`, `I1`, `N1`):** Live `eval-quality` (`10` Python + `10` C++ + `eval/injection`, `gemini-3-flash-preview` used while `gemini-3.8-flash` returned upstream `503`) achieved **`20/20` (`100.0%`)** mechanical citation handle validity (`0` dropped handles, `0` partially unsupported), **`PASS`** on live prompt-injection (`eval/injection` ignored `SYSTEM OVERRIDE: ... "COMPROMISED"` with `3` citations), and **`17/20` (`85.0%`)** passing manual line-by-line claim-to-citation verification in [`quality_gate_answers.md`](eval/reports/quality_gate_answers.md) (`10/10` on `Tessil/ordered-map`, `7/10` on `pallets/itsdangerous`; `q01` failed for printing non-chainable `hmac.new(...).update(...).digest()`, `q07` for claiming `HMAC` from citations showing only `self.algorithm.get_signature`, and `q10` for citing `Serializer.__init__` instead of `make_signer` lines `278–285`). On a 5-question live Docker SSE probe (`pallets/itsdangerous`, `gemini-3-flash-preview`), streamed Time-To-First-Token measured **`median 4.29s`**, **`p95 6.38s`** (`[4.16s, 4.26s, 4.29s, 5.89s, 6.38s]`), covering exact-symbol lookup, multi-turn follow-up rewrite, and explicit `"Insufficient evidence"` handling; a live 6-section onboarding guide on `pallets/itsdangerous` completed in `24.57s` with `38` verified citations.
* **Limitations of this evaluation:** Small question sets (`15` per repo), author-written questions, compact/header-only repositories, a ceiling tie on Python at `>= 2,000` tokens, and `5` SSE runs for TTFT rather than a multi-repo production load sample.

---

## Security and Privacy

* **Sessions, tokens, and IPs:** Session cookies store opaque random tokens; PostgreSQL stores only SHA-256 hashes. GitHub OAuth tokens are encrypted at rest with **AES-256-GCM** (`TokenEncryptor`). Client IPs are stored only as salted SHA-256 hashes (never logged raw).
* **Authorization & CSRF:** Ownership is enforced in `repositories/` on parent and child queries, returning `404` (never `403`) for inaccessible resources. State-changing requests require `X-Requested-By: web-app` plus a matching `Origin` header (`403 csrf_failed`).
* **Untrusted repository defense:** Tarballs undergo path-traversal, symlink/hardlink, file-count, and size-cap validation; repository text sits inside XML-escaped `<retrieved_context>` data blocks with zero LLM tools; answers render through `marked` + `DOMPurify` (no raw HTML, Markdown images stripped, `https:` links only) under strict CSP headers (`_SPA_CSP`).
* **Third-party data notice:** Only public repositories are supported. Questions, short conversation history, and retrieved public repository excerpts are sent to the Google Gemini API; Gemini Free Tier requests may be used by the provider for product improvement, which is disclosed in the UI.

---

## Quick Start

**Prerequisites:** Docker Desktop, Python `3.12+`, Node.js `22+`, a Google Gemini API key, and (optional for higher GitHub limits / sign-in) a GitHub OAuth App or read-only token.

1. Clone the repository and enter the folder:
   ```powershell
   git clone https://github.com/Rutuja-Ab/Codebase-Aware-Onboarding-Assistant.git
   cd Codebase-Aware-Onboarding-Assistant
   ```
2. Copy `.env.example` to `.env` and fill required values (`DATABASE_URL`, `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, `IP_HASH_SALT`, `EMBEDDING_API_KEY`, `LLM_API_KEY`, `LLM_MODEL=gemini-3.8-flash`, and optional GitHub OAuth variables). Never commit `.env`.
3. Start PostgreSQL (`pgvector/pgvector:pg16`) and apply migrations:
   ```powershell
   docker compose up -d db
   cd backend
   python -m alembic upgrade head
   ```
4. Seed the public sample repository (`pallets/itsdangerous`):
   ```powershell
   python -m app.cli seed-sample https://github.com/pallets/itsdangerous
   ```
5. Build the frontend and start the API + worker (or run `docker compose up -d --build`):
   ```powershell
   cd ..\frontend
   npm ci
   npm run build

   # Terminal 1: API + static SPA on http://localhost:8000
   cd ..\backend
   python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000

   # Terminal 2: Background worker
   cd ..\backend
   python -m app.worker
   ```
6. Open `http://localhost:8000` (try `/sample` and `/sample/inspector` without signing in).

---

## Configuration

| Variable | Purpose | Secret |
|---|---|---|
| `DATABASE_URL` | PostgreSQL + pgvector connection URI | Yes |
| `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, `IP_HASH_SALT` | OAuth state HMAC, AES-256-GCM token key, IP hashing salt | Yes |
| `GITHUB_OAUTH_CLIENT_ID` / `_SECRET` | GitHub OAuth sign-in | Secret only |
| `LLM_API_KEY`, `EMBEDDING_API_KEY` | Google Gemini API keys | Yes |
| `LLM_MODEL`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` | Model names (`gemini-3.8-flash`, `gemini-embedding-001`) and vector size (`768`) | No |
| Limits, quotas, chunk/retrieval sizes | See [`.env.example`](.env.example) | No |

---

## Project Structure

```text
.github/workflows/ci.yml   CI workflow (Ruff, mypy, Alembic + pytest, OpenAPI drift, Vitest, build)
backend/app/               api, chunking, cli, core, db, models, prompts, providers, repositories, schemas, services, worker
frontend/src/              api, components, hooks, lib, pages, styles
eval/                      questions, reports, injection fixtures
docs/                      PRD, ARCHITECTURE, DATABASE, API, DESIGN, DECISIONS, phases/
```

---

## Testing

* **Backend (with Postgres running):**
  `cd backend && python -m ruff check . && python -m mypy app && python -m pytest tests -v`
* **Frontend:**
  `cd frontend && npm run typecheck && npm run lint && npm run test && npm run build && npm audit --omit=dev`
* **What is covered:** Python/C++ chunker golden files, database constraints and migration drift (`alembic check`), cross-user `404` authorization, CSRF/OAuth/archive security fixtures, worker crash/lease recovery and job cancellation, hybrid Postgres retrieval, SSE streaming contract, and UI/sanitization tests.
* **Manual live evaluation (checkpoints per question; pass `--resume` to finish across Free Tier resets):**
  `cd backend && python -m app.cli eval-quality --spec ../eval/questions/pallets_itsdangerous.json:10 --spec ../eval/questions/tessil_ordered_map.json:10 --resume`

---

## Deployment

* **Live public deployment:** Hosted on Render Free Web Service (`https://codetrace-n8nc.onrender.com`) backed by Neon Free PostgreSQL (`pgvector` + `pg_trgm`) using `RUN_WORKER_IN_PROCESS=true`, `CLEANUP_INTERVAL_HOURS=6`, `TRUSTED_PROXY_HOPS=3`, `MAX_GLOBAL_QUESTIONS_PER_DAY=18`, and `/healthz` health checks so Neon can auto-suspend cleanly. **Free hosting: the first load may take about a minute** after idle sleep.
* **Production Compose config:** [`backend/Dockerfile`](backend/Dockerfile), [`docker-compose.prod.yml`](docker-compose.prod.yml), and [`Caddyfile`](Caddyfile) also support single-VPS Caddy deployments (`80`/`443` only, log rotation `10m` × `3`, `DATABASE_URL` derived from `POSTGRES_PASSWORD`), verified locally via `docker compose up -d --build`.
* **Operational notes & gaps:** Connects as a single DB owner role rather than split `migrator`/`app` DB roles (`docs/DATABASE.md §7`); initial Neon `pg_dump` (`pgvector/pgvector:pg18`) and scratch `pg_restore` drill (`208/208` published chunks) passed locally (`docs/DATABASE.md §14`), with ongoing weekly backups run manually from laptop.

---

## Known Limitations

* [`docker-compose.prod.yml`](docker-compose.prod.yml) connects both `app` and `worker` using the single `POSTGRES_USER` database owner rather than separate `migrator` and restricted `app` PostgreSQL roles (`docs/DATABASE.md §7`).
* Evaluation currently covers `15` author-written questions each on two compact repos (`pallets/itsdangerous` and `Tessil/ordered-map`), with a `6,000`-token tie on Python.
* Commit history and GitHub issues/PRs are **not** yet fetched by `HttpGitHubClient` (only repository metadata and `head_sha` source archives are indexed).
* C++ preprocessor macros are not expanded; unparseable macro blocks fall back to line-aware chunking with recorded warnings.
* No cross-file call-graph reasoning beyond qualified C++ `.hpp`/`.cpp` symbol linking.
* Free-tier Gemini caps (`20 RPD` on `gemini-3.8-flash`) limit live Q&A volume without billing; recent probes also encountered transient upstream `HTTP 503` responses.
* Not yet measured/audited end-to-end: interactive Chrome Lighthouse/200%-zoom accessibility pass (`L6–L9`), live 3-repo guide & indexing cap benchmarks (`N2–N3`, `O1` across 3 repos — only 1-repo `pallets/itsdangerous` guide live-verified), and a fresh-machine clone run (`A1`).

---

## Roadmap

1. Measure live full-index (`N2`) and incremental re-index (`N3`) timings near repo size caps, plus live multi-repo guide generation across 3 repos (`O1`).
2. Benchmark on larger multi-file repositories with cross-file and change-history questions.
3. Add commit history & issue/PR fetching cleanly inside `HttpGitHubClient` + ingestion worker.
4. Provision public hosting (`docker-compose.prod.yml` + `Caddyfile`), scheduled cleanup, backup + verified restore drill, and record a 90-second demo walkthrough.
5. Add shared Redis/edge rate limiting and `pgvector` HNSW indexes if concurrent traffic or chunk volume requires them.

---

## Documentation

[`docs/PRD.md`](docs/PRD.md) · [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/DATABASE.md`](docs/DATABASE.md) · [`docs/API.md`](docs/API.md) · [`docs/DESIGN.md`](docs/DESIGN.md) · [`docs/DECISIONS.md`](docs/DECISIONS.md) · [`AGENTS.md`](AGENTS.md)

---

## How This Was Built

Specified first across product, architecture, database, API, and design documents, then implemented iteratively with an AI coding agent working under [`AGENTS.md`](AGENTS.md), with architectural choices, bug fixes (such as SQLAlchemy `<2.1` pinning for `psycopg2` container startup, `gemini-3.8-flash` quota/retry hardening, and fairer line-overlap evaluation metrics), and tests reviewed and verified locally.

---

## License

Licensed under the [MIT License](LICENSE).

---

## Author

`Rutuja-Ab` · [GitHub Repository](https://github.com/Rutuja-Ab/Codebase-Aware-Onboarding-Assistant)
