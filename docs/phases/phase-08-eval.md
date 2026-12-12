# Phase 8: Evaluation Harness v1 (Milestone M2)

**Mode:** `YOU` (15-question set, hit-rate metrics, unit tests, running AST vs. naive) + `PAIR` (`run-eval` runner, CLI, report writer, integration tests)  
**Scope:** Phase 8 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`FR-10.1`, `FR-10.2`, `FR-10.4`, `FR-10.5`).

---

## 1. Concept Brief

- **Retrieval hit-rate:** The fraction of evaluation questions whose retrieved context includes at least one expected file (`file_hit_rate`) or expected symbol (`symbol_hit_rate`).
- **Baseline & controlled comparison:** To prove AST-aware chunking actually helps, we index the **exact same repository at the exact same commit SHA** under both `ast` and `naive` fixed-size chunking, using identical embedding model, dimension, `CHUNK_MAX_TOKENS`, and retrieval `top_k` / `token_budget`.
- **Reproducibility:** Every run writes JSON and Markdown reports to `eval/reports/` recording `indexed_sha`, `embedding_model`, `embedding_dim`, `chunk_max_tokens`, and retrieval parameters (`FR-10.5`).

---

## 2. What Was Built

1. **Evaluation question set ([`eval/questions/psf_requests.json`](../../eval/questions/psf_requests.json)):** 15 `psf/requests` questions (`q01`–`q15`) with `expected_files` and `expected_symbols` (`YOU`).
2. **Hit-rate metrics ([`eval_metrics.py`](../../backend/app/services/retrieval/eval_metrics.py)):** `EvalQuestion`, `QuestionEvalResult`, `StrategyEvalSummary`, `evaluate_question_hits()`, and `summarize_eval()` (`YOU`).
3. **Evaluation runner & report writer ([`eval_runner.py`](../../backend/app/services/retrieval/eval_runner.py)):** `load_eval_questions()`, `run_ast_vs_naive_eval()` (indexes and evaluates `ast` vs `naive` on the same SHA), and `write_eval_report()` (outputs JSON + Markdown reports to `eval/reports/`) (`PAIR`).
4. **CLI command ([`cli/__main__.py`](../../backend/app/cli/__main__.py)):** `python -m app.cli run-eval <github_url> --questions <path> [--out-dir ../eval/reports]` (`PAIR`).
5. **Tests:** [`unit/test_eval_metrics.py`](../../backend/tests/unit/test_eval_metrics.py) (`YOU`) and [`integration/test_eval_runner.py`](../../backend/tests/integration/test_eval_runner.py) (`PAIR`).

---

## 3. Commands to Run

1. **Run all unit & security tests:**
   ```powershell
   python -m pytest backend/tests/unit backend/tests/security -v
   ```
2. **Start Postgres (`docker compose up -d db`) and run the full test suite (incl. integration):**
   ```powershell
   docker compose up -d db
   python -m pytest backend/tests -v
   ```
3. **Run the live Milestone M2 AST-vs-naive evaluation on `psf/requests`** (with `EMBEDDING_API_KEY` set in `.env`):
   ```powershell
   cd backend
   python -m app.cli run-eval https://github.com/psf/requests --questions ../eval/questions/psf_requests.json
   ```
   Then inspect the generated report in `eval/reports/psf_requests_ast_vs_naive.md` and record the table in `README.md`!

---

## 4. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words to complete Milestone **M2** (before Phase 9 or pushing):
1. What makes the AST-vs-naive comparison fair?
2. What would invalidate your result?

---

## 5. Real-World Errors Encountered & How They Were Solved

### Issue A: `validation_error Archive contains disallowed symbolic or hard link`
- **Why it occurred:** Real repositories like `psf/requests` can contain benign in-repo symbolic links inside their GitHub archive. Our strict archive extractor initially rejected *every* link entry, aborting extraction.
- **How we solved it:** Updated `_validate_link_member` in [`archive.py`](../../backend/app/services/ingestion/archive.py) so symlinks/hardlinks whose target stays inside `dest_root` are **safely skipped** (never written to disk), while links with absolute paths or `..` path traversal escaping `dest_root` are still rejected as `validation_error`.

### Issue B: `HTTP 429 Too Many Requests` & Long Indexing Duration (`run-eval`)
- **Why it occurred:**
  1. **Short retry backoff:** `GeminiEmbeddingClient` initially only read the HTTP `Retry-After` header and slept `0.5s → 1s → 2s` for `3` retries. Gemini's API omits `Retry-After` and puts `retryDelay` inside the JSON body (`error.details[].retryDelay`), so retries exhausted in ~3.5 seconds and crashed.
  2. **Gemini Free Tier `30,000 TPM` ceiling:** For `gemini-embedding-001`, Google AI Studio's free tier allows **100 RPM**, **30,000 TPM (tokens per minute)**, and **1,000 RPD**. Indexing `psf/requests` produces ~1,364 chunks for `ast` alone plus ~1,300+ for `naive` (~700k–800k tokens total). Firing batches back-to-back burned through 30,000 tokens in seconds, tripping repeated `429` cooldowns.
  3. **All-or-nothing transaction & daily quota:** `run-eval` originally committed only at the very end, so `Ctrl+C` or a late `429` rolled back the completed `ast` index too. Also, once Free Tier's daily quota (`PerDay` RPD/TPD) is exhausted across retries, crossing 4 consecutive minute boundaries still fails and atomic publish deletes incomplete `staged` chunks (`done=200/1364` rolled back).
- **How we tackled and solved it:**
  1. **Rate-limit-aware retry & diagnostics ([`gemini.py`](../../backend/app/providers/embeddings/gemini.py)):** Added `_extract_rate_limit_info` to parse JSON `error.details[].retryDelay`, `violations[].quotaId`, and `error.message`; separated `429` retries (`_MIN_RATE_LIMIT_RETRIES = 6` when `max_retries > 0`) with `15s → 30s → 60s → 65s` cooldown backoff; logged the exact wait time and `quotaId` **before** sleeping; and failed fast (`PermanentProviderError`) if a `PerDay` quota is exhausted instead of waiting 4 minutes.
  2. **Batch sizing & inter-batch pacing ([`.env`](../../.env), [`cli/__main__.py`](../../backend/app/cli/__main__.py)):** Kept `EMBED_BATCH_SIZE=25` (~7k–9k tokens/request, safely below 30k TPM; `100` can exceed 30k TPM in a single call) and added `min_interval_seconds=15.0` pacing in CLI runs so consecutive requests stay near the 30k TPM budget instead of hammering `429`s.
  3. **Live progress logs & per-strategy checkpointing ([`pipeline.py`](../../backend/app/services/ingestion/pipeline.py), [`eval_runner.py`](../../backend/app/services/retrieval/eval_runner.py)):** Logged `done=X/Y` per embedded batch and passed `on_strategy_complete=session.commit` so `ast` is committed as soon as it finishes (allowing hash-based reuse if `naive` is re-run later).

### Latency Note: Will every user request take this long?
- **No — user Q&A requests take ~1–3 seconds.** Asking a question only embeds **1 short query** (~10–30 tokens), runs hybrid SQL search in Postgres, and sends one LLM call; it never re-embeds the repository.
- **First-time repo indexing:** Runs **once** (`ast` only, not twice like `run-eval`), and runs asynchronously in the background worker so HTTP requests stay responsive.
- **Re-indexing:** Unchanged chunks reuse existing vectors from Postgres via SHA-256 `content_hash` (`get_published_embeddings_by_hash`) with **zero** embedding API calls.
- **Why `run-eval` took ~20–25 min:** `run-eval` indexes the entire repo **twice** (`ast` + `naive`) against a **Free Tier 30,000 TPM** quota; on a paid Tier-1 Gemini plan (`1M+ TPM`), the same job finishes in seconds.
