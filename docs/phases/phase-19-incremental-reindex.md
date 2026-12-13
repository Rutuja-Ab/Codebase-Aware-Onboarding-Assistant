# Phase 19 (Backend): Incremental Re-index

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2; S9 Settings UI deferred to later frontend completion)  
**Scope:** Tasks 19.1–19.3 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`FR-7.1`–`FR-7.3`, `NFR-13`, [API.md](../API.md) §4.3 & §7.4, [DATABASE.md](../DATABASE.md) §3.4 & §9.1).

---

## 1. Concept Brief

- **SHA Short-Circuit & Content-Hash Embedding Reuse:** During an `index_incremental` job, the worker first fetches and validates GitHub repository metadata (`fetch_validated_metadata`). When `metadata.head_sha == repo.indexed_sha` (and `embedding_model` + `embedding_dim` still match), it short-circuits before downloading the archive or calling the embedding API. When the SHA changed, it re-chunks the new snapshot, reuses published embeddings from `chunks` by normalized `content_hash`, and embeds only new or modified chunks.
- **Non-Destructive Atomic Swap (`FR-7.3`, [DATABASE.md](../DATABASE.md) §3.4):** Because `mark_repository_indexing()` preserves `repo.status == 'ready'` on already-ready repositories and `mark_repository_failed_if_never_ready()` leaves `repo.status` and `repo.error_summary` untouched when `repo.indexed_sha` is already set, existing `published` chunks remain queryable throughout the job and even if re-indexing fails. `publish_staged_chunks()` atomically removes superseded chunks (including deleted files) and flips the staged chunks to `published`.

---

## 2. What Was Built

1. **Re-index Endpoint & Service Gate:**
   - Added `trigger_reindex()` in [`services/repos/service.py`](../../backend/app/services/repos/service.py) enforcing owner-only auth (`401`/`404`), `ready` status (`409 repo_not_ready`), active job exclusion (`409 job_in_progress`), and `check_reindex_cooldown()` (`429 reindex_cooldown` with `Retry-After`).
   - Added `POST /api/v1/repos/{repo_id}/reindex` returning `202` `{ "job": JobSummary }` with `Location` header in [`api/repos.py`](../../backend/app/api/repos.py).
2. **Incremental Pipeline Short-Circuit:**
   - Extracted `fetch_validated_metadata()` in [`services/ingestion/fetch.py`](../../backend/app/services/ingestion/fetch.py) and added `head_sha == repo.indexed_sha` short-circuiting in [`services/ingestion/pipeline.py`](../../backend/app/services/ingestion/pipeline.py) so unchanged repos skip archive download, chunking, and embedding while preserving existing published chunks.
3. **Tests & OpenAPI Sync:**
   - Added [`test_reindex.py`](../../backend/tests/integration/test_reindex.py) covering auth/CSRF, preconditions, cooldown (`Retry-After`), unchanged SHA short-circuit, full-index equivalence (adds/edits/deletes + embedding reuse), and failure isolation.
   - Regenerated `frontend/src/api/schema.ts`.

---

## 3. Commands to Run

```powershell
Push-Location frontend; npm run generate:api; npm run typecheck; Pop-Location
python -m pytest backend/tests/integration/test_reindex.py -v
python -m pytest backend/tests -v
```
