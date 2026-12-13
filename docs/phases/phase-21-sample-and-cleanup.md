# Phase 21: Sample Repo Seeding, Anonymous Journey & Retention Cleanup

**Mode:** `DRAFT` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2)  
**Scope:** Tasks 21.1–21.3 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) ([DATABASE.md](../DATABASE.md) §9.3, §13).

---

## 1. Plain-Language Explanation

1. **Idempotent Sample Seeding (`seed-sample`):**
   - `seed_sample_repository()` ensures there is a single public system-owned sample repository (`is_sample = true`, `owner_user_id IS NULL`) indexed with AST chunking.
   - Re-running `seed-sample` on the same repository when it is already `ready` at the current GitHub `head_sha` (with matching embedding model/dimension) is a no-op (`"already_ready"`), preventing duplicate rows or wasted embedding API quota.
   - Passing `--enqueue-only` lets deployments with a separate worker queue `index_full` asynchronously, while `--replace` safely flips `is_sample` to a new demo repo.
2. **Retention Cleanup (`cleanup`):**
   - `run_retention_cleanup()` removes expired data without touching active user work:
     - **Expired sessions (`expires_at <= now`):** Deleting expired rows in `sessions` cascades via `ON DELETE CASCADE` to anonymous `conversations`, `messages`, `citations`, and `feedback`.
     - **Old `usage_counters` (`> 7 days`):** Keeps daily quota tracking bounded while preserving recent IP counters (so IP quotas survive cookie clearing).
     - **Orphan `staged` chunks:** Sweeps leftover `staged` rows whose jobs already finished (`succeeded`/`failed`) or whose worker lease expired past the grace window.
     - **Old terminal `jobs` (`> 30 days`):** Deletes old finished jobs while **always keeping the newest job per repository** (using PostgreSQL `DISTINCT ON (repo_id)`).

---

## 2. New Concepts

- **Idempotency in CLI seeding:** Running the command multiple times converges to the same database state without creating duplicates or re-doing completed work.
- **Cascading retention:** Deleting expired parent `sessions` rows lets Postgres `ON DELETE CASCADE` atomically purge ephemeral anonymous threads.
- **`DISTINCT ON` latest-record preservation:** Ensures every repository retains its most recent job record (`latest_job` / cooldown timestamp) even after older job history ages past 30 days.

---

## 3. Commands to Run

```powershell
# Seed or verify the public sample repository (inline or --enqueue-only)
Push-Location backend; python -m app.cli seed-sample https://github.com/pallets/itsdangerous; Pop-Location

# Run retention cleanup sweep
Push-Location backend; python -m app.cli cleanup; Pop-Location

# Run Phase 21 tests
python -m pytest backend/tests/integration/test_phase21_sample_and_cleanup.py -v
```
