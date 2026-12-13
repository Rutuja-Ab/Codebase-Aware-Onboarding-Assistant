# Phase 13: Conversations, Streaming Q&A, Citations, Feedback & Starter Questions

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2)  
**Scope:** Phase 13 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`API.md` §4.4, §5, §7.5, §7.8, §8.2, §9.1; `DATABASE.md` §3.7–§3.11; `PRD.md` `FR-5.3–FR-5.6`).

---

## 1. Concept Brief

- **Mutually exclusive conversation ownership (`owner_xor`) & frozen citations (`parent_xor`):** `conversations` belongs either to a signed-in `user_id` or to an anonymous `session_id` (used only on the public sample repository). `citations` stores immutable snapshots (`label`, `file_path`, line range, `commit_sha`, `issue_number`, `snippet`) per message or guide so historical citations remain intact even after a repository re-index.
- **SSE over `POST /conversations/{id}/messages`:** Preconditions (`404` ownership, `409 repo_not_ready`, `409 repo_reindex_required`, `409 conversation_busy`, `429 quota_exceeded`) execute synchronously as normal JSON errors before entering `text/event-stream`. Once streaming starts, the protocol emits `start` → `status(retrieving)` → `sources` → `status(generating)` → `token*` → `done` (authoritative after citation validation) or `error` with keep-alive comments (`STREAM_KEEPALIVE_SECONDS`).
- **Quota refund & partial persistence:** Daily question quotas are reserved atomically before streaming. Provider/retrieval failures before any output refund the quota (`partial: false`), while failures or disconnects mid-stream persist the partial answer as `status = incomplete` without refunding (`partial: true`).
- **Multi-turn query rewrite (`FR-5.5`):** Follow-up turns rewrite implicit pronouns/context into a standalone search query using delimited `<conversation_history>` and `<followup_question>` blocks before running hybrid retrieval; single-turn questions skip the extra LLM call.

---

## 2. What Was Built

1. **Models & Migration `0004`:**
   - Added `MessageRole`, `MessageStatus`, `FeedbackRating`, `GuideStatus` to [`enums.py`](../../backend/app/models/enums.py).
   - Created [`conversation.py`](../../backend/app/models/conversation.py), [`onboarding_guide.py`](../../backend/app/models/onboarding_guide.py), [`message.py`](../../backend/app/models/message.py), [`citation.py`](../../backend/app/models/citation.py), [`feedback.py`](../../backend/app/models/feedback.py), exported them in [`models/__init__.py`](../../backend/app/models/__init__.py), and added Alembic migration [`0004_conversations_and_qa.py`](../../backend/app/db/migrations/versions/0004_conversations_and_qa.py).
2. **Repositories, Auth, Schemas & Starter Questions:**
   - Added identity-aware queries in [`repositories/conversations.py`](../../backend/app/repositories/conversations.py), [`repositories/messages.py`](../../backend/app/repositories/messages.py), [`repositories/citations.py`](../../backend/app/repositories/citations.py), [`repositories/feedback.py`](../../backend/app/repositories/feedback.py), and `get_repo_structure_summary()` in [`repositories/chunks.py`](../../backend/app/repositories/chunks.py).
   - Added `authorize_conversation_owner()` in [`services/auth/identity.py`](../../backend/app/services/auth/identity.py).
   - Created [`schemas/conversations.py`](../../backend/app/schemas/conversations.py) and template-based [`starter_questions.py`](../../backend/app/services/repos/starter_questions.py).
3. **Follow-up Rewrite, Citation URLs & Streaming Service:**
   - Added [`rewrite_system_v1.txt`](../../backend/app/prompts/rewrite_system_v1.txt), [`rewrite_user_v1.txt`](../../backend/app/prompts/rewrite_user_v1.txt), `build_rewrite_prompts()` in [`prompts.py`](../../backend/app/services/answering/prompts.py), and [`rewrite.py`](../../backend/app/services/answering/rewrite.py).
   - Extended [`citations.py`](../../backend/app/services/answering/citations.py) with `build_github_url()`, `build_citation_label()`, and `build_provisional_citations()`.
   - Implemented `ConversationTurnTracker`, CRUD/feedback/citation services, and `stream_question_sse()` in [`conversation_service.py`](../../backend/app/services/answering/conversation_service.py).
4. **Routes & Tests:**
   - Wired provider dependencies in [`dependencies.py`](../../backend/app/api/dependencies.py) and [`main.py`](../../backend/app/main.py), added `GET /repos/{repo_id}/starter-questions` in [`api/repos.py`](../../backend/app/api/repos.py), and created [`api/conversations.py`](../../backend/app/api/conversations.py).
   - Added [`test_rewrite_and_starter.py`](../../backend/tests/unit/test_rewrite_and_starter.py) and [`test_conversations_api.py`](../../backend/tests/integration/test_conversations_api.py).

---

## 3. Commands to Run

```powershell
Push-Location backend; python -m alembic upgrade head; Pop-Location
python -m pytest backend/tests -v
```
