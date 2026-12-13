# Phase 23: Hardening and NFR Verification

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2)  
**Scope:** Tasks 23.1–23.5 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`NFR-1`–`NFR-19`, [ARCHITECTURE.md](../ARCHITECTURE.md) §14–§16).

---

## 1. Concept Brief

- **Stale-Lease Recovery (`worker/__main__.py`, `repositories/jobs.py`):** If a worker crashes mid-job, `recover_stale_running_jobs()` scans expired `running` leases (`lease_expires_at < now`), deletes leftover `staged` chunks, re-queues jobs with remaining attempts (`attempt < max_attempts`), or fails exhausted jobs while preserving `ready` repositories' existing indexes.
- **Production Worker Loop:** Replaced the Phase 1 worker placeholder with `run_worker_cycle()` + `SIGINT`/`SIGTERM` loop dispatching `recover_stale_running_jobs()`, `process_next_queued_job()`, and `process_next_guide_job()`.
- **Security & Dependency Audits:** Verified `.env` / `backend/.env` are git-ignored, zero secret patterns appear in tracked files, strict `_API_CSP` vs `_SPA_CSP` separation is enforced, and `npm audit --omit=dev` findings (`react-router-dom@6.x`) are recorded below.

---

## 2. Audit & Hardening Findings

1. **Worker Loop & Crash Recovery (`23.3`):**
   - Added `recover_stale_running_jobs()` in [`repositories/jobs.py`](../../backend/app/repositories/jobs.py) and implemented `run_worker_cycle()` + `main()` in [`worker/__main__.py`](../../backend/app/worker/__main__.py).
   - Verified in [`test_hardening_drills.py`](../../backend/tests/integration/test_hardening_drills.py) (`3 passed`): mid-job crash lease recovery, GitHub `429` (`Retry-After`) + LLM outage envelopes without stack trace leaks, and NFR retrieval/incremental reuse timing.
2. **Secret-Leak & Git Hygiene (`23.2`):**
   - `git check-ignore -v .env backend\.env`: both ignored via `.gitignore:2:.env`.
   - `Select-String -Path (git ls-files) -Pattern "AIzaSy|ghp_|gho_[A-Za-z0-9]{10,}|BEGIN RSA PRIVATE KEY"`: 0 matches.
3. **Frontend Dependency Audit (`23.2`):**
   - `npm audit --omit=dev` in `frontend/` reported **2 vulnerabilities (1 moderate, 1 high)** in `react-router` / `react-router-dom@6.28.0` (fixable in `react-router-dom@7.18.7`, a major-version upgrade).
4. **Full Verification:**
   - Frontend: `tsc --noEmit`, `eslint .`, `vitest run` (`4 files, 11 passed`), `vite build` all passed.
   - Backend: `python -m pytest backend/tests/integration/test_hardening_drills.py -v` (`3 passed`) and full `python -m pytest backend/tests -v`.

---

## 3. Commands to Run

```powershell
python -m pytest backend/tests/integration/test_hardening_drills.py -v
python -m pytest backend/tests -v
Push-Location frontend; npm run typecheck; npm run lint; npm run test; npm run build; Pop-Location
```
