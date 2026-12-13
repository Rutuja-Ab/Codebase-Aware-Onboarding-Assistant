# Phase 12: Repositories, Jobs, and Sample API

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2)  
**Scope:** Phase 12 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`API.md` §4.2–§4.3, §5, §7.1–§7.4, §7.8, §8.2, `NFR-6`).

---

## 1. Concept Brief

- **Asynchronous repository onboarding (`202 Accepted`):** `POST /api/v1/repos` validates the URL (`parse_github_repo_url` blocking SSRF), checks `repo_limit_reached` (`409`) and duplicate repos (`409 repo_already_added`), performs one fast GitHub metadata check (`is_private`, `size_kb`), inserts `Repository` (`queued`) and `Job` (`queued`), and returns `202` with `Location: /api/v1/jobs/{job_id}`.
- **"Delete wins" cancellation (`NFR-6`, Task 12.6):** `DELETE /api/v1/repos/{repo_id}` deletes the repo and cascades away jobs and chunks; worker checkpoints inside `index_repository` detect repository deletion before staging, between embedding batches, and inside the `publish` savepoint so deleted repos never publish orphan chunks.
- **UI capabilities & safe job retries:** `RepositorySummary` exposes server-computed `capabilities` (`can_ask`, `can_reindex`, `can_delete`, `can_generate_guide`), and `POST /api/v1/jobs/{job_id}/retry` only allows retrying the latest `failed` job of a repo (`409 job_not_retryable` otherwise).

---

## 2. What Was Built

1. **URL shorthand, schemas & repository/job queries:**
   - Added `allow_shorthand=True` (`owner/repo`) in [`github_url.py`](../../backend/app/services/ingestion/github_url.py).
   - Created [`schemas/repos.py`](../../backend/app/schemas/repos.py) (`CreateRepoRequest`, `RepositorySummary`, `RepoListResponse`, `CreateRepoResponse`, `JobSummary`, `JobResponse`, `SampleRepoResponse`).
   - Extended [`repositories/repositories.py`](../../backend/app/repositories/repositories.py) (`get_owned_repo_by_name`, keyset-paginated `list_repositories_for_owner`, `repository_exists`) and [`repositories/jobs.py`](../../backend/app/repositories/jobs.py) (`get_latest_job_for_repo`, `get_latest_jobs_for_repos`, `has_active_job_for_repo`, `claim_next_queued_job`).
2. **Lifecycle service & worker cancellation:**
   - Created [`services/repos/service.py`](../../backend/app/services/repos/service.py).
   - Added `RepositoryDeletedCancellation` in [`worker/runner.py`](../../backend/app/worker/runner.py) and `existing_job`, `cancellation_check`, and `process_next_queued_job()` in [`services/ingestion/pipeline.py`](../../backend/app/services/ingestion/pipeline.py).
3. **HTTP routers & app wiring:**
   - Created [`api/repos.py`](../../backend/app/api/repos.py) (`/api/v1/sample`, `/api/v1/repos`, `/api/v1/repos/{repo_id}`) and [`api/jobs.py`](../../backend/app/api/jobs.py) (`/api/v1/jobs/{job_id}`, `/api/v1/jobs/{job_id}/retry`).
   - Added `get_github_client_for_caller()` in [`api/dependencies.py`](../../backend/app/api/dependencies.py) and wired routers in [`main.py`](../../backend/app/main.py).
4. **Integration tests:**
   - [`integration/test_repos_and_jobs_api.py`](../../backend/tests/integration/test_repos_and_jobs_api.py): full error-code matrix, non-owner & sample-repo `404` checks, delete cascade, job retry, and worker mid-run cancellation.

---

## 3. Commands to Run

```powershell
python -m pytest backend/tests/integration/test_repos_and_jobs_api.py -v
python -m pytest backend/tests -v
```

---

## 4. Explain-Back Quiz

Answer in your own words to mark **Phase 12** done:
1. **Why does `POST /api/v1/repos` return `202 Accepted` with a `Location` header instead of indexing the repository synchronously during the HTTP request?**
2. **How does the worker guarantee "delete wins" if a user deletes a repository while its indexing job is already running?**
