# Phase 20 (Backend): Chunk Inspector

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2; S8 UI deferred to later frontend completion)  
**Scope:** Task 20.1 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`FR-9.1`–`FR-9.2`, [API.md](../API.md) §4.6, §5, §7.7, §8.1).

---

## 1. Concept Brief

- **AST vs Fallback Visibility:** The Chunk Inspector exposes read-only file and chunk metadata over `published` code and documentation chunks (`source_type IN ('code', 'doc')`), ignoring `staged` work-in-progress chunks and non-file records. Files combining AST and regional fallback chunks report `chunking_method = "mixed"` and count toward `fallback_files` in the repo-wide `summary`.
- **Safe Metadata Queries & Zero Vector Leakage:** `GET /api/v1/repos/{repo_id}/files/chunks` accepts `path` as a query parameter so nested paths containing slashes route cleanly; both `path` and `path_prefix` reject backslashes and `..` traversal (`422 validation_error`). Database projections exclude `embedding`, `content_hash`, and `search_vector`. Access follows `O/Sample` rules (`authorize_repo_read(..., allow_sample=True)`).

---

## 2. What Was Built

1. **Inspector Queries ([`repositories/chunks.py`](../../backend/app/repositories/chunks.py)):**
   - Added `list_published_file_summaries()` (cursor-paginated file aggregates + repo-wide `ast_files`/`fallback_files` summary) and `list_published_chunks_for_file()` (safe column projection ordered by `chunk_index`, `start_line`, `id`).
2. **Schemas, Service & Routes:**
   - Added `FileSummary`, `FileInspectorSummary`, `RepoFilesResponse`, `InspectorChunk`, and `FileChunksResponse` in [`schemas/repos.py`](../../backend/app/schemas/repos.py).
   - Added `normalize_inspector_path()`, `list_repo_files()`, and `get_repo_file_chunks()` in [`services/repos/inspector.py`](../../backend/app/services/repos/inspector.py).
   - Mounted `GET /api/v1/repos/{repo_id}/files` and `GET /api/v1/repos/{repo_id}/files/chunks` in [`api/repos.py`](../../backend/app/api/repos.py).
3. **Tests & OpenAPI Sync:**
   - Added [`test_inspector_api.py`](../../backend/tests/integration/test_inspector_api.py) and regenerated `frontend/src/api/schema.ts`.

---

## 3. Commands to Run

```powershell
Push-Location frontend; npm run generate:api; npm run typecheck; Pop-Location
python -m pytest backend/tests/integration/test_inspector_api.py -v
python -m pytest backend/tests -v
```
