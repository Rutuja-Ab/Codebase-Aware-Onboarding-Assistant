# Phase 6: Embedding, Staging & Atomic Publish Pipeline (Lean — Milestone M1)

**Mode:** `PAIR` (Gemini `EmbeddingClient`, staging, hash reuse, pipeline, CLI) + `YOU` (`publish_staged_chunks` atomic transaction)  
**Scope:** Lean Phase 6 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`FR-2.4`–`FR-2.5`, `FR-4.1`, `FR-4.6`, `NFR-6`, `DATABASE.md` §9.1).

---

## 1. Concept Brief

- **Batching & dimension checks:** Sending up to `EMBED_BATCH_SIZE` chunks per Gemini `batchEmbedContents` request cuts HTTP overhead, and checking `len(vec) == EMBEDDING_DIM` (`768`) prevents mismatched vectors from corrupting the index.
- **Embedding reuse by `content_hash`:** Before calling the embedding API, the embed stage queries existing `published` chunks by `(repo_id, content_hash)` (only when `embedding_model` and `embedding_dim` match) so unchanged code skips API calls.
- **Atomic publish (`DATABASE.md` §9.1):** New chunks are written as `staged` (invisible to retrieval). In **one transaction**, publish locks the repository row, deletes superseded `published` chunks *before* flipping `staged → published` (avoiding unique-index collisions), updates repo metadata (`indexed_sha`, counts, `status='ready'`), and marks the job `succeeded`.

---

## 2. What Was Built (`PAIR` Mode)

1. **[providers/embeddings/gemini.py](../../backend/app/providers/embeddings/gemini.py) (`GeminiEmbeddingClient`):** Batched REST client for `gemini-embedding-001` (`outputDimensionality=768`), retries on `429`/`5xx`/timeouts with backoff + jitter, dimension check.
2. **[repositories/chunks.py](../../backend/app/repositories/chunks.py):** `insert_staged_chunks`, `get_staged_chunks_for_job`, `get_published_embeddings_by_hash`, `update_staged_chunk_embeddings`, `delete_staged_chunks_for_job`, and the **`publish_staged_chunks` stub for your `YOU`-mode task**.
3. **[repositories/repositories.py](../../backend/app/repositories/repositories.py) & [jobs.py](../../backend/app/repositories/jobs.py):** `get_or_create_system_repository`, `mark_repository_indexing`, `mark_repository_failed_if_never_ready`, and `record_job_warnings`.
4. **[services/ingestion/pipeline.py](../../backend/app/services/ingestion/pipeline.py) (`index_repository`):** Runs `FETCH → CHUNK → EMBED → PUBLISH`, cleans up orphan `staged` chunks on failure, and isolates publish in a savepoint.
5. **[cli/\_\_main\_\_.py](../../backend/app/cli/__main__.py):** `python -m app.cli index-repo <github_url> [--strategy ast|naive] [--sample]`.
6. **Tests:** [`unit/test_gemini_embeddings.py`](../../backend/tests/unit/test_gemini_embeddings.py) and [`integration/test_indexing_pipeline.py`](../../backend/tests/integration/test_indexing_pipeline.py).

---

## 3. Your Turn (`YOU` Mode): Implement `publish_staged_chunks`

Open [`backend/app/repositories/chunks.py`](../../backend/app/repositories/chunks.py) and implement `publish_staged_chunks(...)` following the exact 5-step order in `DATABASE.md` §9.1:

1. **Lock the repository row:** Query `Repository` by `id == repo_id` with `.with_for_update()` (use `session.scalar(select(Repository).where(Repository.id == repo_id).with_for_update())`). Raise `ValueError` if missing.
2. **Delete old published chunks first** (so flipping staged chunks won't collide with `chunks_nk_file`!):
   - `session.execute(delete(Chunk).where(Chunk.repo_id == repo_id, Chunk.state == ChunkState.PUBLISHED.value))`
3. **Flip this job's staged chunks to `published` and clear `job_id`:**
   - `session.execute(update(Chunk).where(Chunk.repo_id == repo_id, Chunk.job_id == job_id, Chunk.state == ChunkState.STAGED.value).values(state=ChunkState.PUBLISHED.value, job_id=None))`
   - Capture `published_count = int(result.rowcount or 0)`!
4. **Update `Repository` fields:**
   - `repo.indexed_sha = indexed_sha`
   - `repo.files_indexed = files_indexed`
   - `repo.chunks_published = published_count`
   - `repo.embedding_model = embedding_model`
   - `repo.embedding_dim = embedding_dim`
   - `repo.last_indexed_at = datetime.now(UTC)`
   - `repo.status = RepoStatus.READY.value`
   - `repo.error_summary = None`
5. **Mark the job `succeeded`** (fetch `Job` by `id == job_id`, set `status = JobStatus.SUCCEEDED.value`, `finished_at = datetime.now(UTC)`), `session.flush()`, and return `published_count`.

---

## 4. Commands to Run

1. **Test your publish transaction + full pipeline:**
   ```powershell
   python -m pytest backend/tests/integration/test_indexing_pipeline.py -v
   ```
   Expected: `4 passed`.
2. **Run the entire test suite:**
   ```powershell
   python -m pytest backend/tests -v
   ```
3. **Milestone M1 — Index a real public Python repo (`psf/requests`) from the CLI** (after adding `EMBEDDING_API_KEY` and `GITHUB_SERVER_TOKEN` to `.env`):
   ```powershell
   cd backend
   python -m app.cli index-repo https://github.com/psf/requests --sample
   ```

---

## 5. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words before starting Phase 7:
1. What goes wrong if chunks become visible before embedding finishes?
2. Why delete superseded chunks before flipping staged ones?
