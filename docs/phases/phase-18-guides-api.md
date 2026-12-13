# Phase 18 (Backend): Onboarding Guides

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2; S7 UI deferred to later frontend completion)  
**Scope:** Tasks 18.1–18.4 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`FR-6.1–FR-6.4`, `API.md` §4.5, §7.6, §9.1, `DATABASE.md` §3.5, §9.2).

---

## 1. Concept Brief

- **Sequential multi-section generation (`FR-6.1`–`FR-6.2`):** Rather than asking the LLM to write an entire guide at once, `generate_onboarding_guide()` runs 6 targeted retrieval + generation steps (`Project overview`, `Architecture and directory map`, `Key modules`, `How to build, run, and test`, `Where to start contributing`, `Glossary`), re-numbering valid citations across sections (`[1]..[n]`) and falling back to `"Insufficient evidence"` when retrieved context is empty.
- **Durable section checkpointing & resume:** After each section completes, its Markdown (`## Section Title`) and frozen `Citation` rows are committed to `onboarding_guides` and `citations`, and `jobs.progress_done` advances. If a transient failure happens mid-run, retrying via `POST /api/v1/jobs/{job_id}/retry` carries `guide_id` forward so the worker resumes from the next missing section without duplicate citations.
- **Atomic completion & latest-3 pruning ([DATABASE.md](../DATABASE.md) §9.2):** `complete_guide_and_prune()` marks the guide `complete`, prunes `complete` versions beyond the latest 3 (cascading old guide citations), and marks the job `succeeded` in one transaction.
- **Quota refund & owner-only download:** Failing permanently before any section is saved refunds the daily `guide` quota; `generating` guides return `404` on `/guides/{id}` and `/download`; downloads include a self-contained `## Sources` section of server-built GitHub links.

---

## 2. What Was Built

1. **`jobs.guide_id` FK & Repository:**
   - Added `guide_id` FK (`onboarding_guides.id`, `ON DELETE SET NULL`) + check constraint in [`models/job.py`](../../backend/app/models/job.py) and Alembic migration [`0005_job_guide_fk.py`](../../backend/app/db/migrations/versions/0005_job_guide_fk.py).
   - Updated [`repositories/jobs.py`](../../backend/app/repositories/jobs.py), [`repositories/citations.py`](../../backend/app/repositories/citations.py), [`services/repos/service.py`](../../backend/app/services/repos/service.py), and created [`repositories/guides.py`](../../backend/app/repositories/guides.py).
2. **Guide Generator, Prompts & Endpoints:**
   - Added [`guide_system_v1.txt`](../../backend/app/prompts/guide_system_v1.txt), [`guide_user_v1.txt`](../../backend/app/prompts/guide_user_v1.txt), `build_guide_section_prompts()` in [`prompts.py`](../../backend/app/services/answering/prompts.py), [`sections.py`](../../backend/app/services/guides/sections.py), and [`services/guides/service.py`](../../backend/app/services/guides/service.py).
   - Added [`schemas/guides.py`](../../backend/app/schemas/guides.py), [`api/guides.py`](../../backend/app/api/guides.py), and registered the router in [`main.py`](../../backend/app/main.py) and [`openapi.py`](../../backend/app/api/openapi.py).
3. **Tests & OpenAPI Sync:**
   - Added [`test_guides_api.py`](../../backend/tests/integration/test_guides_api.py) and regenerated `frontend/src/api/schema.ts`.

---

## 3. Commands to Run

```powershell
Push-Location backend; python -m alembic upgrade head; Pop-Location
Push-Location frontend; npm run generate:api; Pop-Location
python -m pytest backend/tests/integration/test_guides_api.py -v
python -m pytest backend/tests -v
```
