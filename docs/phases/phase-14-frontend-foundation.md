# Phase 14: Frontend Foundation

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2)  
**Scope:** Phase 14 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`ARCHITECTURE.md` §4; [DESIGN.md](../DESIGN.md)).

---

## 1. Concept Brief

- **OpenAPI Type Generation (`schema.ts`):** Exporting FastAPI's OpenAPI specification via [`openapi.py`](../../backend/app/api/openapi.py) into `frontend/src/api/schema.ts` ensures TypeScript types and Pydantic schemas share a single source of truth without needing a live Postgres database during codegen.
- **Same-Origin Client & CSRF Protection:** Every mutating API call in [`client.ts`](../../frontend/src/api/client.ts) sends `credentials: "same-origin"` plus `X-Requested-By: web-app` and normalizes all API §8.2 error envelopes (`code`, `message`, `details`, `retry_after`, `request_id`).
- **Safe Markdown & Untrusted Repo Content:** [`markdown.ts`](../../frontend/src/lib/markdown.ts) strips raw HTML typed inside Markdown, blocks all `<img>` / media tags (preventing image-based data exfiltration), sanitizes with DOMPurify, and permits only `https://` links (`target="_blank" rel="noopener noreferrer"`).
- **SSE over `fetch` & Same-Origin Serving:** [`stream.ts`](../../frontend/src/lib/stream.ts) parses chunked `text/event-stream` responses incrementally (ignoring `: keep-alive` comments and emitting `stream_truncated` if closed early), while FastAPI [`main.py`](../../backend/app/main.py) serves `frontend/dist` with strict CSP separation between API routes and the SPA.

---

## 2. What Was Built

1. **Vite + React + Strict TypeScript Scaffold:**
   - Added [`package.json`](../../frontend/package.json), [`tsconfig.json`](../../frontend/tsconfig.json), [`vite.config.ts`](../../frontend/vite.config.ts) (`/api`, `/healthz`, `/readyz` dev proxy), [`eslint.config.js`](../../frontend/eslint.config.js), and [`openapi.py`](../../backend/app/api/openapi.py) (`npm run generate:api` → `src/api/schema.ts`).
2. **Core Frontend Libraries & Design System Tokens:**
   - Created [`tokens.css`](../../frontend/src/styles/tokens.css) and [`global.css`](../../frontend/src/styles/global.css) from [DESIGN.md](../DESIGN.md).
   - Created [`client.ts`](../../frontend/src/api/client.ts), [`markdown.ts`](../../frontend/src/lib/markdown.ts), and [`stream.ts`](../../frontend/src/lib/stream.ts).
3. **Session Context, Shared States & Router Shell:**
   - Created [`useSession.tsx`](../../frontend/src/hooks/useSession.tsx), [`States.tsx`](../../frontend/src/components/States.tsx), [`SafeMarkdown.tsx`](../../frontend/src/components/SafeMarkdown.tsx), [`Layout.tsx`](../../frontend/src/components/Layout.tsx), [`Pages.tsx`](../../frontend/src/pages/Pages.tsx), [`App.tsx`](../../frontend/src/App.tsx), and [`main.tsx`](../../frontend/src/main.tsx).
4. **Same-Origin SPA Serving & Tests:**
   - Updated [`middleware.py`](../../backend/app/core/middleware.py), [`ratelimit.py`](../../backend/app/core/ratelimit.py), and [`main.py`](../../backend/app/main.py) to serve `frontend/dist` safely while keeping API `404`s and strict API CSP isolated.
   - Added Vitest tests ([`markdown.test.ts`](../../frontend/src/lib/markdown.test.ts), [`stream.test.ts`](../../frontend/src/lib/stream.test.ts), [`client.test.ts`](../../frontend/src/api/client.test.ts)) and backend test [`test_spa_and_openapi.py`](../../backend/tests/integration/test_spa_and_openapi.py).

---

## 3. Commands to Run

```powershell
Push-Location frontend; npm run generate:api; npm run typecheck; npm run lint; npm test; npm run build; Pop-Location
python -m pytest backend/tests -v
```
