# Problems Faced & Solutions Log (Phases 5–9)

Chronological record of every technical issue hit from **Phase 5 (Chunking)** through **Phase 9 (Answering, Repo Switch, and Gemini Model Migration)**, why each occurred, and how it was solved.

---

## Summary Timeline

| # | Area / Phase | Symptom | Root Cause | Solution |
|---|---|---|---|---|
| 1 | Phase 5 — CLI/Pytest | `ERROR: file or directory not found: backend/tests/...` | Running `backend/tests/...` while already `cd`'d inside `backend/` | Run `tests/...` from `backend/`, or `backend/tests/...` from repo root |
| 2 | Phase 5 — Python Chunker | Incomplete AST splitting & syntax fallback wiring | Initial draft lacked decorator unwrapping, oversized class splitting, small-unit merging, and line-split fallback | Added `_unwrap_definition`, class method splitting, `_emit_line_split_ast`, merging, and golden tests |
| 3 | Phase 6 — Publish & `.env` | `publish_staged_chunks` errors & missing env vars | Unaligned ORM/enum types; `.env` not auto-loaded when running commands | Implemented 5-step atomic publish; added `.env` auto-loading in `config.py` |
| 4 | Phase 7 — Hybrid Retrieval | `snake_case` keywords missed; intent/fusion signature mismatch | Postgres `simple` FTS splits on `_`; initial `intent.py`/`fusion.py` didn't match repo types | Built adjacent-phrase `(<->)` `tsquery` clauses; aligned `QueryIntent` and RRF |
| 5 | Phase 8 — Eval Metrics | `eval_metrics.py` attribute errors & 2 failed unit tests | Mismatch with `AssembledChunk` (`item.chunk.*`) and test assertions | Fixed `eval_metrics.py` and `test_eval_metrics.py` |
| 6 | Phase 8 — Missing API Key | `EMBEDDING_API_KEY must be set...` | `.env` key left empty (`EMBEDDING_API_KEY=`) | Populated Google AI Studio API key in `.env` |
| 7 | Phase 8 — GitHub Tarball | `validation_error Archive contains disallowed symbolic or hard link` | Strict extractor rejected harmless in-repo symlinks inside `psf/requests` | Safely skip in-repo links while still rejecting escaping/absolute links |
| 8 | Phase 8 — Gemini `429` & Timeout | `HTTP 429` loop, lost work on `Ctrl+C`, `PerDay` exhaustion | Short `0.5s–2s` backoff; `psf/requests` (1,364 AST chunks) exceeded Free Tier `30,000 TPM` + daily quota; same-project key reuse | Added JSON `retryDelay` & `quotaId` parsing, `PerDay` fast-fail, `15s` CLI pacing, per-strategy `commit`, `EMBED_BATCH_SIZE=25`, **switched sample repo to `pallets/itsdangerous`**, and created key in a **new project** |
| 9 | Phase 9 — Prompt Security | `chunk_file()` `TypeError` & extra `<retrieved_context>` tag | Keyword-only signature; injected literal opening tag in `README.md` | Fixed kwargs in test; escaped both opening and closing XML delimiters in `prompts.py` |
| 10 | Phase 9 — Postgres Stopped | `OperationalError: Connection refused` on port `5433` | Docker Postgres container stopped after system restart | Run `docker compose up -d db` before integration tests / CLI commands |
| 11 | Phase 9 — Gemini LLM `404` | `HTTP 404 Not Found` on `gemini-2.5-flash` | `gemini-2.5-flash` retired/deprecated on `v1beta` | Queried `/v1beta/models` and migrated default & `.env` to **`gemini-3.8-flash`** |
| 12 | Phase 9 — Gemini Stream Timeout | `TransientProviderError: LLM stream request timed out` | `gemini-3.8-flash` defaults to `thinkingLevel: "MEDIUM"`, exceeding `30s` TTFT | Set `thinkingLevel: "LOW"`, skipped thought parts, raised CLI timeout to `60s` |

---

## Detailed Breakdown

### 1. Pytest Path Not Found (`backend/tests/...`)
- **Symptom:** Running `python -m pytest backend/tests/unit/test_python_chunker.py -v` or `python -m pytest backend/tests -v` returned `ERROR: file or directory not found`.
- **Why it occurred:** The PowerShell prompt was already inside `D:\Rutuja\TY\RAG\backend` (`rootdir: D:\Rutuja\TY\RAG\backend`), so pytest looked for `D:\Rutuja\TY\RAG\backend\backend\tests`.
- **How we solved it:** Run `python -m pytest tests -v` when inside `backend/`, or `cd ..` first and run `python -m pytest backend/tests -v` from the repository root.

---

### 2. Phase 5: Python AST Chunker (`chunking/python.py`) & `chunks.py`
- **Symptom:** Early errors in `chunking/` and failing chunker tests; initial AST draft emitted raw top-level nodes without splitting oversized classes or merging tiny adjacent statements.
- **Why it occurred:** Naive AST iteration splits neither huge classes (`max_tokens=512`) nor huge functions, drops decorator spans if unwrapped carelessly, and creates noisy 1-line chunks for imports/constants.
- **How we solved it:**
  - Updated [`python.py`](file:///d:/Rutuja/TY/RAG/backend/app/chunking/python.py) with `_unwrap_definition` (keeps `@decorator` attached), oversized class splitting into `ClassName.method_name` chunks (`parent_symbol` + `# file: ... | scope: ...` headers), `_emit_line_split_ast` for oversized methods/functions, small adjacent module statement merging within `max_tokens`, and `ChunkParseError` fallback to line-aware chunking with recorded `ChunkWarning`s.
  - Verified with golden tests in [`test_python_chunker.py`](file:///d:/Rutuja/TY/RAG/backend/tests/unit/test_python_chunker.py).

---

### 3. Phase 6: Atomic Publish (`publish_staged_chunks`) & `.env` Loading
- **Symptom:** Errors in initial `publish_staged_chunks` draft, plus having to manually export `$env:DATABASE_URL` in every new PowerShell terminal.
- **Why it occurred:** `publish_staged_chunks` must lock the repository row and delete old `published` chunks *before* flipping `staged -> published` to avoid unique-index collisions (`DATABASE.md` §9.1). Separately, `pydantic`/OS settings did not auto-read the repo-root `.env` file unless parsed explicitly.
- **How we solved it:**
  - Implemented the 5-step atomic publish sequence in [`chunks.py`](file:///d:/Rutuja/TY/RAG/backend/app/repositories/chunks.py) and tested crash safety & hash reuse in [`test_indexing_pipeline.py`](file:///d:/Rutuja/TY/RAG/backend/tests/integration/test_indexing_pipeline.py).
  - Added `resolve_default_env_file()` and `parse_env_file()` in [`config.py`](file:///d:/Rutuja/TY/RAG/backend/app/core/config.py#L175-L219) (and test integration in [`conftest.py`](file:///d:/Rutuja/TY/RAG/backend/tests/integration/conftest.py)), keeping `.env.example` names-only and `.env` git-ignored.

---

### 4. Phase 7: Hybrid Retrieval (`intent.py`, `fusion.py`, `chunks.py`)
- **Symptom:** Signature/type mismatches in initial `intent.py` / `fusion.py` and `snake_case` code identifiers failing keyword matching.
- **Why it occurred:** Postgres `to_tsvector('simple', ...)` tokenizes `snake_case` words like `prepare_request` into separate lexemes (`prepare`, `request`). Plain `OR` queries match unrelated occurrences of `request` everywhere.
- **How we solved it:**
  - Aligned [`intent.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/retrieval/intent.py), [`fusion.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/retrieval/fusion.py), and [`test_intent_and_fusion.py`](file:///d:/Rutuja/TY/RAG/backend/tests/unit/test_intent_and_fusion.py) with `QueryIntent`, `ChunkCandidate`, and `source_weights`.
  - Updated `_extract_keyword_tokens` in [`chunks.py`](file:///d:/Rutuja/TY/RAG/backend/app/repositories/chunks.py#L253-L270) to convert `snake_case` terms into adjacent-phrase `tsquery` clauses (`(prepare <-> request)`).

---

### 5. Phase 8: Evaluation Metrics (`eval_metrics.py`)
- **Symptom:** Syntax/attribute errors in `eval_metrics.py` and 2 failing assertions in `test_eval_metrics.py`.
- **Why it occurred:** `AssembledChunk` wraps `chunk` as `item.chunk` (`item.chunk.file_path`, `item.chunk.qualified_symbol_name`), rather than exposing chunk fields directly on `item`.
- **How we solved it:** Fixed [`eval_metrics.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/retrieval/eval_metrics.py) and [`test_eval_metrics.py`](file:///d:/Rutuja/TY/RAG/backend/tests/unit/test_eval_metrics.py).

---

### 6. Phase 8: Missing `EMBEDDING_API_KEY`
- **Symptom:** `EMBEDDING_API_KEY must be set in .env or environment to run run-eval`.
- **Why it occurred:** `.env` had been copied from `.env.example` without populating `EMBEDDING_API_KEY`.
- **How we solved it:** Added a Google AI Studio key to `EMBEDDING_API_KEY=` in `.env`.

---

### 7. Phase 8: Symlink Rejection on Real GitHub Archive (`psf/requests`)
- **Symptom:** `RuntimeError: Indexing failed for psf/requests (ast): validation_error Archive contains disallowed symbolic or hard link.`
- **Why it occurred:** Security checks in [`archive.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/ingestion/archive.py) initially rejected *every* tar symlink/hardlink, including harmless in-repo symlinks shipped inside `psf/requests`.
- **How we solved it:** Replaced unconditional rejection with `_validate_link_member` in [`archive.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/ingestion/archive.py#L50-L77): links with absolute targets or `..` escaping `dest_root` still fail with `validation_error`, while benign in-repo links are **safely skipped** (never extracted to disk).

---

### 8. Phase 8: Gemini `HTTP 429`, Slow Pacing, Daily Quota & Switching Repo (`psf/requests` → `pallets/itsdangerous`)
- **Symptom:**
  1. First run crashed quickly with `HTTP 429 Too Many Requests`.
  2. Subsequent runs stalled silently for minutes, lost progress on `Ctrl+C`, and eventually crossed 4 consecutive minute boundaries (`:47`, `:48`, `:49`, `:50`) returning `429` at `:00` after reaching `done=200/1364`.
  3. Replacing the API key inside the *same* Google Cloud project still hit quota after 25 chunks.
- **Why it occurred:**
  1. **Retry parsing:** Gemini omits the HTTP `Retry-After` header and puts `retryDelay` inside JSON `error.details[]`. Our initial `0.5s → 1s → 2s` backoff (3 retries) gave up in ~3.5 seconds.
  2. **Free Tier `30,000 TPM` & `PerDay` limits:** Google AI Studio Free Tier for `gemini-embedding-001` enforces **100 RPM**, **30,000 TPM (tokens per minute)**, and **1,000 RPD** (daily quota resets at midnight Pacific Time ≈ **1:30 PM IST**).
  3. **Repo size (`psf/requests`):** `psf/requests` produced **1,364 AST chunks** alone (~2,700+ chunks / ~700k–800k tokens across `ast` + `naive`), requiring ~25+ minutes at `30,000 TPM` and exhausting the daily quota across attempts. Atomic publish also rolled back partial `staged` embeddings (`200/1364`) when `ast` failed.
  4. **Project-scoped quotas:** Google Cloud enforces AI Studio quotas **per project**, not per key; creating a second key in the same project shared the exhausted quota bucket. (Shell `$env:EMBEDDING_API_KEY` variables also override `.env` if set in the same terminal.)
- **How we solved it:**
  1. **Smart rate-limit handling ([`gemini.py`](file:///d:/Rutuja/TY/RAG/backend/app/providers/embeddings/gemini.py)):** Added `_extract_rate_limit_info` to parse JSON `retryDelay`, `error.message`, and `violations[].quotaId`; added up to 6 `429` retries (`15s → 30s → 60s → 65s`); logged the delay and `quotaId` **before** sleeping; and added fast-fail (`PermanentProviderError`) when `PerDay` quota is exhausted.
  2. **Pacing, visibility & checkpointing:** Set `EMBED_BATCH_SIZE=25` in `.env` (safely below `30,000 TPM` per request, whereas `100` can exceed `30k TPM` in one call), added `min_interval_seconds=15.0` CLI pacing in [`__main__.py`](file:///d:/Rutuja/TY/RAG/backend/app/cli/__main__.py), logged `done=X/Y` per batch in [`pipeline.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/ingestion/pipeline.py), and added `on_strategy_complete=session.commit` in [`eval_runner.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/retrieval/eval_runner.py) so completed `ast` chunks are persisted immediately.
  3. **Changed sample/eval repo (`psf/requests` → `pallets/itsdangerous`):** Permitted by [`DECISIONS.md`](file:///d:/Rutuja/TY/RAG/docs/DECISIONS.md#L39) (`"owner may change"`), switched to `pallets/itsdangerous` (`49` files, **208 AST + 87 naive = 295 chunks total**, ~9× smaller) with [`pallets_itsdangerous.json`](file:///d:/Rutuja/TY/RAG/eval/questions/pallets_itsdangerous.json).
  4. **New Google Cloud project API key:** Generated an API key in a fresh Google Cloud project, completing Milestone M2 (`100.0%` file & symbol hit-rates across `q01`–`q15` at commit `672971d66a2ef9f85151e53283113f33d642dabd` in [`pallets_itsdangerous_ast_vs_naive.md`](file:///d:/Rutuja/TY/RAG/eval/reports/pallets_itsdangerous_ast_vs_naive.md) and [`README.md`](file:///d:/Rutuja/TY/RAG/README.md)).

---

### 9. Phase 9: Prompt-Injection Test (`chunk_file` & Delimiter Escaping)
- **Symptom:** `test_prompt_injection.py` failed first with `TypeError: chunk_file() takes 0 positional arguments`, and then failed `assert user_prompt.count("<retrieved_context>") == 1`.
- **Why it occurred:** `chunk_file` enforces keyword-only args (`file_path=..., content=...`). More importantly, our planted malicious `README.md` inside [`eval/injection/README.md`](file:///d:/Rutuja/TY/RAG/eval/injection/README.md) included both `</retrieved_context>` and `<retrieved_context>` tags, and `_sanitize_data_block()` originally escaped only closing tags (`</...>`).
- **How we solved it:** Fixed keyword arguments in [`test_prompt_injection.py`](file:///d:/Rutuja/TY/RAG/backend/tests/security/test_prompt_injection.py) and updated `_sanitize_data_block()` in [`prompts.py`](file:///d:/Rutuja/TY/RAG/backend/app/services/answering/prompts.py) to escape both opening and closing `<retrieved_context>` and `<user_question>` tags.

---

### 10. Phase 9: Postgres Container Stopped After Restart
- **Symptom:** Integration tests errored with `psycopg2.OperationalError: connection to server at "localhost", port 5433 failed: Connection refused`.
- **Why it occurred:** After a system restart on a new day, the Docker container (`rag-db-1`) was not running yet.
- **How we solved it:** Started Postgres with `docker compose up -d db` in the local terminal (after which all 107 tests passed).

---

### 11. Phase 9: `HTTP 404 Not Found` on `gemini-2.5-flash`
- **Symptom:** `python -m app.cli ask ...` failed with `PermanentProviderError: Gemini LLM API rejected stream request (HTTP 404)` on `models/gemini-2.5-flash:streamGenerateContent`.
- **Why it occurred:** Google deprecated/retired the `gemini-2.5` Flash lineup on the `v1beta` endpoint.
- **How we solved it:**
  - Queried `GET /v1beta/models` using the project API key to verify active `generateContent` Flash models (`gemini-3.6-flash`, `gemini-3.7-flash`, `gemini-3.8-flash`, etc.).
  - Updated the default Flash model to **`gemini-3.8-flash`** across [`providers/llm/gemini.py`](file:///d:/Rutuja/TY/RAG/backend/app/providers/llm/gemini.py), [`cli/__main__.py`](file:///d:/Rutuja/TY/RAG/backend/app/cli/__main__.py), [`DECISIONS.md`](file:///d:/Rutuja/TY/RAG/docs/DECISIONS.md), [`README.md`](file:///d:/Rutuja/TY/RAG/README.md), and [`phase-09-answering.md`](file:///d:/Rutuja/TY/RAG/docs/phases/phase-09-answering.md), and set `LLM_MODEL=gemini-3.8-flash` in `.env`.

---

### 12. Phase 9: `TransientProviderError: LLM stream request timed out` on `gemini-3.8-flash`
- **Symptom:** `ask` with real `gemini-3.8-flash` timed out after retries (`LLM stream request timed out`).
- **Why it occurred:** `gemini-3.8-flash` defaults to **`thinkingLevel: "MEDIUM"`**, causing internal reasoning on a ~6,000-token context prompt to take longer than the default `30s` HTTP read timeout before sending the first SSE text event.
- **How we solved it:**
  - Updated [`providers/llm/gemini.py`](file:///d:/Rutuja/TY/RAG/backend/app/providers/llm/gemini.py) to pass `generationConfig.thinkingConfig.thinkingLevel = "LOW"` for `gemini-3.*` non-TTS models (cutting Time-To-First-Token) and ignore internal `"thought": true` parts in `_extract_candidate_text`.
  - Raised the CLI stream timeout floor to `60.0s` in [`cli/__main__.py`](file:///d:/Rutuja/TY/RAG/backend/app/cli/__main__.py#L259-L265) and added a regression unit test in [`test_gemini_llm.py`](file:///d:/Rutuja/TY/RAG/backend/tests/unit/test_gemini_llm.py).
  - Verified live `ask` completed with `"status": "complete"`, `"model": "gemini-3.8-flash"`, `"partially_unsupported": false`, `"dropped_handles": []`, and `latency_ms: 21994` (`107 passed` across `backend/tests`).
