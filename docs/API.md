# API: Codebase-Aware Onboarding Assistant

**Status:** Draft v0.1 · **Source of truth:** PRD.md v1.0, ARCHITECTURE.md v0.1, DATABASE.md v0.1 · **Audience:** Coding agent and product owner

---

## 0. Document Notes

- **[API#]** = API Decision. Items marked *Proposed* extend or refine earlier documents and need approval (§17).
- This document defines **contracts** (paths, fields, codes, rules). It contains no application code.
- Two kinds of communication are covered: **client ↔ backend** (§3–§8) and **backend ↔ external services** (§10–§13).
- This API is for the product's own frontend only. It is not a public developer API (no API keys, no third-party clients).

---

## 1. Conventions

| Topic | Rule |
|---|---|
| Base path | `/api/v1`. Health endpoints are unversioned (`/healthz`, `/readyz`). |
| Origin | Same origin as the frontend. **No CORS** is enabled. No wildcard origins ever. |
| Format | JSON, UTF-8. Requests with a body must send `Content-Type: application/json`. |
| Field names | `snake_case`. Enumerated values are lowercase strings. |
| IDs | UUIDs as strings. |
| Time | ISO 8601 in UTC (e.g., `2026-12-09T10:30:00Z`). |
| Unknown fields | Rejected in requests (`validation_error`). Clients may ignore unknown fields in responses. |
| Body size | JSON bodies limited to 64 KB (`payload_too_large` above that). |
| Request ID | Every response carries `X-Request-ID`. The same ID appears in logs and in error bodies. |
| Caching | All authenticated and user-scoped responses send `Cache-Control: no-store`. |
| Versioning | Additive changes (new optional fields, new endpoints) stay in v1. Breaking changes require `/api/v2`. Frontend and backend ship together, so drift risk is low. |
| Schema | FastAPI generates the OpenAPI schema. The frontend generates its types from it (ARCHITECTURE §4.3). The interactive docs UI is **disabled in production** (`ENABLE_API_DOCS`). |
| Timeouts | Non-streaming requests: 30 s server limit. Streams: `STREAM_MAX_SECONDS`. |

### 1.1 Success codes
`200` read or update · `201` created (conversation) · `202` accepted, work continues in a background job · `204` success, no body · `302` redirect (OAuth only).

### 1.2 Response shapes
- **Single resource:** returned directly as an object (no wrapper).
- **List:** `{ "items": [...], "next_cursor": "<opaque string or null>" }`.
- **Error:** always this envelope, for every non-2xx response:

```json
{ "error": { "code": "quota_exceeded", "message": "Daily question limit reached.",
  "details": { "limit": "question", "resets_at": "2026-12-10T00:00:00Z" },
  "retry_after": 41230, "request_id": "..." } }
```
`details` and `retry_after` appear only when relevant. `message` is safe to show to users. Internals (stack traces, provider text, tokens, SQL) never appear.

### 1.3 Pagination and filtering
- **Cursor pagination** on growing lists: `limit` (default 20, max 100) and `cursor` (opaque, taken from `next_cursor`). Sort order is fixed per endpoint and stated below. A malformed cursor returns `validation_error`.
- **Not paginated (bounded by design):** guides (latest 3), conversation messages (capped at 200, oldest first), chunks of one file (capped at 500), usage.
- **Filtering** only where a screen needs it: inspector files (`path_prefix`, `language`, `method`) and Q&A source filters (§7.5).

---

## 2. Request Handling Pipeline

Every request passes the same ordered checks, so behavior is consistent and the cheapest checks run first:

1. Request ID assigned, body size checked.
2. **Abuse throttle** per client (§9.2).
3. **Session resolved** (cookie → hashed lookup → expiry/idle check).
4. **CSRF check** on state-changing methods (§3.2).
5. **Schema validation** of path, query, and body.
6. **Authorization** of the resource (§3.3). Inaccessible resources return `not_found`.
7. **State preconditions** (repo ready, no active job, etc.).
8. **Quota check and reservation** (§9.1).
9. Execute. On failure, refund the quota where the rules in §9.1 say so.

---

## 3. Authentication and Authorization

### 3.1 Sessions
- Cookie-based sessions (ARCHITECTURE §8.2): `HttpOnly`, `Secure` in production, `SameSite=Lax`. The cookie holds only a random opaque value. **No tokens are ever stored in browser storage or returned in JSON.**
- **Signed-in** session: created at OAuth callback. **Anonymous** session (no user): created lazily, only when a visitor starts a conversation on the sample repo.
- A fresh session ID is always issued at login (prevents session fixation). Anonymous threads are not carried over to the signed-in account.
- Expired or missing session on a protected endpoint → `401 unauthenticated`. The UI redirects to sign-in and returns to the same page (PRD §10.3).

### 3.2 CSRF protection (API-5)
All `POST`, `PUT`, `PATCH`, `DELETE` requests must:
1. Carry the header `X-Requested-By: web-app` (a custom header that cross-site pages cannot send), **and**
2. Have an `Origin` header matching the configured `APP_BASE_URL`.

Failure → `403 csrf_failed`. `GET` requests never change state. The OAuth login and callback are `GET` redirects protected by the OAuth `state` value instead.

### 3.3 Access levels
| Code | Meaning |
|---|---|
| **P** | Public, no session needed |
| **S** | Any session (anonymous or signed-in), limited as noted |
| **U** | Signed-in user |
| **O** | Signed-in **owner** of the repository |
| **O/Sample** | Owner of the repo, **or anyone** when the repo is the sample repo (`is_sample`) |
| **Conv** | The owner of the conversation: the signed-in user who created it, or the anonymous session that created it |

**Rules (server-side, always):**
1. Ownership is checked in the repository layer on every request. The client is never trusted to say who owns what.
2. A resource that exists but is not accessible returns **`404 not_found`**, never 403, so existence is not revealed.
3. Child resources (messages, citations, feedback, guides, jobs, chunks) are authorized **through their parent**, never by their own ID alone.
4. Write operations on the sample repo or any system-owned repo (delete, re-index, guides) return `404` to everyone. They happen only through CLI commands.
5. The `capabilities` object in repository responses (§5) is a UI hint. It never replaces server checks.

---

## 4. Endpoint Catalog

Paths are relative to `/api/v1` unless noted.

### 4.1 Authentication and session
| Method | Path | Access | Purpose | Success |
|---|---|---|---|---|
| GET | `/auth/github/login` | P | Start GitHub sign-in | 302 |
| GET | `/auth/github/callback` | P | Finish sign-in, create session | 302 |
| POST | `/auth/logout` | S | End the session | 204 |
| GET | `/me` | P | Current user, or `null` user when not signed in (API-1) | 200 |

### 4.2 Reference and quota
| Method | Path | Access | Purpose | Success |
|---|---|---|---|---|
| GET | `/sample` | P | The sample repo reference | 200 |
| GET | `/usage` | P | Remaining daily quota for the caller | 200 |

### 4.3 Repositories and jobs
| Method | Path | Access | Purpose | Success |
|---|---|---|---|---|
| POST | `/repos` | U | Validate a repo URL, create it, enqueue the first index | 202 |
| GET | `/repos` | U | List the caller's repos (newest first) | 200 |
| GET | `/repos/{repo_id}` | O/Sample | Repo detail incl. latest job summary | 200 |
| DELETE | `/repos/{repo_id}` | O | Delete the repo and all derived data | 204 |
| POST | `/repos/{repo_id}/reindex` | O | Enqueue an incremental re-index | 202 |
| GET | `/repos/{repo_id}/starter-questions` | O/Sample | 3–5 suggested questions for an empty chat (API-7) | 200 |
| GET | `/jobs/{job_id}` | O | Job progress (polled by the UI) | 200 |
| POST | `/jobs/{job_id}/cancel` | O | Stop an active queued or running job safely | 200 |
| POST | `/jobs/{job_id}/retry` | O | Retry a failed job as a **new** job (API-2) | 202 |

### 4.4 Conversations and Q&A
| Method | Path | Access | Purpose | Success |
|---|---|---|---|---|
| POST | `/repos/{repo_id}/conversations` | O/Sample | Start a thread (creates an anonymous session if needed) | 201 |
| GET | `/repos/{repo_id}/conversations` | O/Sample, Conv only | List the caller's own threads (newest first) | 200 |
| GET | `/conversations/{conversation_id}` | Conv | Thread with messages and citation metadata | 200 |
| POST | `/conversations/{conversation_id}/messages` | Conv | Ask a question. **Streamed answer** (§7.5) | 200 stream |
| GET | `/citations/{citation_id}` | via parent | Full cited snippet for the Source Viewer (API-2) | 200 |
| PUT | `/messages/{message_id}/feedback` | Conv | Rate an answer (idempotent upsert, API-3) | 200 |

### 4.5 Onboarding guides
| Method | Path | Access | Purpose | Success |
|---|---|---|---|---|
| POST | `/repos/{repo_id}/guides` | O | Enqueue guide generation | 202 |
| GET | `/repos/{repo_id}/guides` | O | List complete versions (latest 3), no content | 200 |
| GET | `/guides/{guide_id}` | O | Guide content and citation metadata | 200 |
| GET | `/guides/{guide_id}/download` | O | Markdown file download | 200 |

### 4.6 Chunk inspector (read-only)
| Method | Path | Access | Purpose | Success |
|---|---|---|---|---|
| GET | `/repos/{repo_id}/files` | O/Sample | Files with chunk counts and chunking method | 200 |
| GET | `/repos/{repo_id}/files/chunks` | O/Sample | Chunks of one file (`path` query parameter) | 200 |

The inspector is open on the sample repo so the evaluator journey J6 works without sign-in (DATABASE DB-11).

### 4.7 Operations (unversioned)
| Method | Path | Access | Purpose |
|---|---|---|---|
| GET, HEAD | `/healthz` | P | Liveness: process is up (`HEAD` supported for external uptime probes) |
| GET | `/readyz` | P | Readiness: database reachable, migrations current, embedding dimension matches. Returns only ok / not ok, **no internal detail**. |

**Deliberately absent:** endpoints to edit repos, edit messages, delete conversations, export data, manage users, or list other users' data. None are in the PRD.

---

## 5. Shared Response Objects

Fields not listed are **never** returned (see §14.1).

| Object | Fields |
|---|---|
| **User** | `id`, `username`, `avatar_url` |
| **Repository** | `id`, `github_owner`, `github_name`, `default_branch`, `status` (`queued`/`indexing`/`ready`/`failed`), `indexed_sha`, `last_indexed_at`, `counts` {`files`, `chunks`, `commits`, `issues_prs`}, `is_sample`, `error_summary` (first-index failures only), `latest_job` (Job summary or null), `capabilities` {`can_ask`, `can_reindex`, `can_delete`, `can_generate_guide`}, `created_at` |
| **Job** | `id`, `repo_id`, `type`, `status` (`queued`/`running`/`succeeded`/`failed`), `stage`, `progress` {`done`, `total`}, `warnings` [{`path`, `reason`}] (capped), `error` {`code`, `message`} or null, `can_retry`, `created_at`, `started_at`, `finished_at` |
| **Conversation** | `id`, `repo_id`, `preview` (first question, truncated server-side), `created_at` |
| **Message** | `id`, `conversation_id`, `role`, `content`, `status` (`complete`/`incomplete`), `partially_unsupported`, `citations` [Citation], `my_feedback` (`helpful`/`not_helpful`/null), `created_at` |
| **Citation (summary)** | `id`, `ordinal`, `label`, `source_type`, `file_path`, `start_line`, `end_line`, `commit_sha`, `issue_number`, `github_url` |
| **Citation (full)** | Citation summary plus `snippet` |
| **Guide** | `id`, `repo_id`, `version`, `indexed_sha`, `status`, `created_at`, `completed_at`. The detail view adds `content_md` and `citations`. |
| **FileSummary** | `path`, `language`, `chunk_count`, `chunking_method` (`ast`/`fallback`/`heading`/`mixed`) |
| **InspectorChunk** | `chunk_index`, `symbol_name`, `qualified_symbol_name`, `symbol_kind`, `parent_symbol`, `start_line`, `end_line`, `chunking_method`, `token_count`, `text` |
| **Usage** | `day`, `resets_at`, `limits` {`question`, `guide`} each {`limit`, `used`, `remaining`}, `repos` {`limit`, `used`} (signed-in only) |

**Citation rules:**
- Markers appear in `content` / `content_md` as `[n]`, where `n` is a citation `ordinal`. Clients convert a marker **only** if it is outside code spans and code blocks **and** its number exists in the same payload's citation list (API-8).
- **`github_url` is built by the server** from the repo, the stored SHA, path, and line range (or the commit or issue number). Clients and models never supply URLs.
- Message payloads carry **summaries**. The `snippet` is fetched on demand via `GET /citations/{id}` when the Source Viewer opens.

---

## 6. Authentication Endpoints in Detail

### 6.1 `GET /auth/github/login`
- **Query:** `return_to` (optional, relative path only).
- **Behavior:** generates a random `state`, stores it with the validated `return_to` in a short-lived signed cookie (10 min, HttpOnly, SameSite=Lax), then redirects (302) to GitHub's authorization page with the configured client ID, redirect URI, minimal scope, and `state`.
- **Validation:** `return_to` must start with a single `/` and must not contain `//`, a scheme, or a host. Otherwise it is ignored (prevents open redirects).

### 6.2 `GET /auth/github/callback`
- **Query:** `code`, `state` (or `error` if the user declined).
- **Behavior:**
  1. Compare `state` with the cookie. Mismatch → redirect to `/` with `auth_error=state_mismatch`.
  2. If GitHub returned `error=access_denied` → redirect with `auth_error=access_denied`.
  3. Exchange `code` for a token **server-to-server** (the OAuth client secret never leaves the server).
  4. Fetch the public profile. Create or update the user (username and avatar refreshed).
  5. Store the token **encrypted** (DATABASE §10). Create a new session and set the cookie.
  6. Redirect to `return_to`, default `/repos`.
- **Any other failure** (GitHub unreachable, bad response): redirect to `/` with `auth_error=provider_error`. No details in the URL.

### 6.3 `POST /auth/logout`
Deletes the session row, clears the cookie, returns 204. Idempotent. The stored GitHub token is kept so that already-queued background jobs for the user can finish. It is deleted if GitHub reports it invalid (§10.1).

### 6.4 `GET /me`
Returns `{ "user": { ... } }` for a signed-in session and `{ "user": null }` otherwise. It never returns `401`, so the landing page can load without error noise (API-1).

---

## 7. Resource Endpoints in Detail

### 7.1 `POST /repos`
- **Body:** `url` (string, 1–200 chars).
- **Accepted forms:** `https://github.com/{owner}/{repo}` (optional `.git`, trailing slash) or `{owner}/{repo}`. Anything else (other hosts, deeper paths, query strings) → `repo_url_invalid`. The URL is **parsed into owner and name only. It is never fetched as given**, which prevents server-side request forgery.
- **Synchronous steps:** validate → check repo limit → check duplicate → one GitHub metadata call (existence, visibility, size, default branch, head SHA) → create repository (`queued`) and job → return.
- **Response:** `202` with `{ "repo": Repository, "job": Job }` and `Location: /api/v1/jobs/{job_id}`.
- **Errors:** `repo_url_invalid` (422), `repo_not_found_on_github` (422), `repo_not_public` (422), `repo_too_large` (422, `details` has `limit_mb` and `size_mb`), `repo_already_added` (409, `details.repo_id`), `repo_limit_reached` (409, `details.limit`), `github_unavailable` (502), `github_rate_limited` (503 with `retry_after`).
- File-count limits are only known after download, so they surface as a **job** failure with the same `repo_too_large` code.

### 7.2 `GET /repos`, `GET /repos/{repo_id}`
- List returns only `chunking_strategy = ast` repos owned by the caller, newest first, cursor-paginated.
- Detail includes `latest_job` so the UI can show progress without a second call. System-owned eval repos are never returned.

### 7.3 `DELETE /repos/{repo_id}`
Hard delete of the repo and everything beneath it (DATABASE §4). Returns 204. If a job is running, it is canceled safely first: the delete wins and the job stops at its next checkpoint without publishing. Not available for the sample repo (`404`).

### 7.4 `POST /repos/{repo_id}/reindex`, jobs
- **Re-index:** no body. Requires status `ready` (`repo_not_ready` 409), no active job (`job_in_progress` 409), and the cooldown (`reindex_cooldown` 429 with `retry_after`). Returns `202 { "job": Job }`.
- **`GET /jobs/{job_id}`:** polled while a job is active (the UI polls every few seconds and stops when status is `succeeded` or `failed`).
- **`POST /jobs/{job_id}/cancel`:** stops a **queued** or **running** job owned by the caller (`job_not_cancelable` 409 otherwise). Marks the job `failed` with `error.code = "job_canceled"`, cleans up staged chunks, and leaves any existing `ready` index intact. Returns `200 { "job": Job }`.
- **`POST /jobs/{job_id}/retry`:** allowed only for a **failed** job that is the latest job of its repo (`job_not_retryable` 409 otherwise). Creates a new job of the same type and returns `202 { "job": Job }`.

### 7.5 Conversations and the streamed answer

**`POST /repos/{repo_id}/conversations`** — no body. Returns `201` with the Conversation. For anonymous visitors on the sample repo this also creates the anonymous session cookie.

**`POST /conversations/{conversation_id}/messages`**

| Field | Rule |
|---|---|
| `content` | Required. 1–2,000 characters after trimming. |
| `filters.source_types` | Optional list from `code`, `doc`, `commit`, `issue`, `pr`. Default: all. |
| `filters.path_prefix` | Optional, up to 300 chars, forward slashes, no `..`. |

**Preconditions:** repo `ready` (`repo_not_ready` 409), the repo's embedding model matches the running configuration (`repo_reindex_required` 409), no other answer in flight for this conversation (`conversation_busy` 409, so message order stays consistent), quota available.

**Response:** `200` with `Content-Type: text/event-stream`, **sent over the POST response** and read by the frontend with a streaming fetch. No WebSocket. Errors found *before* streaming starts (validation, auth, quota, preconditions) return a normal JSON error with the proper status code and no stream.

| Event | Payload | Purpose |
|---|---|---|
| `start` | `user_message_id`, `assistant_message_id` | Stream accepted |
| `status` | `phase`: `retrieving` or `generating` | Drives "Searching the codebase…" (PRD §10.1) |
| `sources` | provisional Citation summaries for retrieved candidates | Sources appear as they resolve |
| `token` | `text` | Next piece of answer text |
| `done` | final `content`, validated `citations`, `partially_unsupported`, `status`, `usage` (remaining quota) | **Authoritative result.** Replaces any provisional rendering. |
| `error` | `code`, `message`, `retryable`, `partial` (true if text was already sent) | Failure after the stream began. Stream closes. |

- A keep-alive comment is sent every `STREAM_KEEPALIVE_SECONDS`.
- **Citation validation happens before `done`:** markers that do not map to a retrieved chunk are removed (FR-5.7).
- **Client disconnect:** the server cancels generation. Any text produced is saved with `status = incomplete`.
- **Mid-stream failure:** an `error` event is sent, partial text is saved as `incomplete`, and the conversation stays usable.
- The client **must not auto-retry** a stream. The UI offers "Try again", which submits a new request.

**`GET /conversations/{id}`** returns `{ "conversation": ..., "messages": [...] }`, up to 200 messages, oldest first, with citation summaries and the caller's own feedback.

**`GET /citations/{citation_id}`** returns the full Citation (including `snippet`). Authorized through the citation's parent message or guide.

**`PUT /messages/{message_id}/feedback`** — body: `rating` (`helpful` or `not_helpful`, required), `comment` (optional, ≤ 2,000 chars). Creates or replaces the single rating for that message (idempotent). Only assistant messages (`validation_error` otherwise).

### 7.6 Guides
- **`POST /repos/{repo_id}/guides`:** no body. Requires `ready`, no active job (`job_in_progress`), and quota. Returns `202 { "guide": Guide (status generating), "job": Job }`.
- **`GET /repos/{repo_id}/guides`:** complete versions only, newest first, latest 3.
- **`GET /guides/{guide_id}`:** full content and citation summaries. Only `complete` guides are readable (`not_found` while generating).
- **`GET /guides/{guide_id}/download`:** `Content-Type: text/markdown; charset=utf-8` with `Content-Disposition: attachment` and a sanitized filename. The file contains the guide text with a "Sources" section listing server-built GitHub links for each marker, so the downloaded file is self-contained.

### 7.7 Inspector
- **`GET /repos/{repo_id}/files`:** code and doc files only. Filters: `path_prefix`, `language`, `method` (`ast`, `fallback`, `heading`). Sorted by path, cursor-paginated. The response also carries `summary` {`ast_files`, `fallback_files`}.
- **`GET /repos/{repo_id}/files/chunks?path=...`:** required `path` (the path is a query parameter because it contains slashes). Returns the file's chunks in order. Embeddings and content hashes are never returned.
- Both read only `published` chunks.

### 7.8 Reference endpoints
- **`GET /sample`:** returns the sample repo's public summary (`id`, owner/name, `indexed_sha`, `status`), or `404` if none is seeded.
- **`GET /usage`:** signed-in callers get user quotas and repo usage. Anonymous callers get the per-IP sample-question quota only.
- **`GET /repos/{repo_id}/starter-questions`:** returns `{ "items": [string, ...] }` (3–5 items). Built **server-side from fixed templates plus the repo's top-level structure**, with no model call and no storage (API-7).

---

## 8. Validation and Error Conventions

### 8.1 Validation
- Validation uses declarative schemas. Path, query, and body are all validated before any business logic.
- Field-level problems return `422 validation_error` with `details.fields` as a list of {`field`, `reason`}. Malformed JSON returns `400 invalid_request`.
- Text is trimmed, length-bounded, and stored as given (output encoding happens at rendering time, ARCHITECTURE §4.4).
- Paths from clients are normalized and rejected if they contain `..` or backslashes. They are only ever used as query values against stored metadata, never as filesystem paths.

### 8.2 Error code catalog
| HTTP | Code | When | Retryable |
|---|---|---|---|
| 400 | `invalid_request` | Malformed JSON | No |
| 401 | `unauthenticated` | No valid session on a protected endpoint | After sign-in |
| 403 | `csrf_failed` | Missing header or bad Origin (the **only** use of 403) | No |
| 404 | `not_found` | Missing **or inaccessible** resource | No |
| 409 | `repo_not_ready` | Repo not `ready` | Later |
| 409 | `repo_reindex_required` | Repo index uses a different embedding model | After re-index |
| 409 | `job_in_progress` | A job is already active for the repo | Later |
| 409 | `conversation_busy` | An answer is already streaming in this thread | Later |
| 409 | `repo_already_added` | Duplicate repo for this user | No |
| 409 | `repo_limit_reached` | Per-user repo limit reached (no time-based reset) | After deleting a repo |
| 409 | `job_not_retryable` | Job is not a failed latest job | No |
| 409 | `job_not_cancelable` | Job is already finished (`succeeded` or `failed`) | No |
| 413 | `payload_too_large` | Body over 64 KB | No |
| 422 | `validation_error`, `repo_url_invalid`, `repo_not_found_on_github`, `repo_not_public`, `repo_too_large` | Input or repo not acceptable | No |
| 429 | `quota_exceeded` | Daily question or guide limit. `details.limit`, `details.resets_at`. | After reset |
| 429 | `reindex_cooldown` | Re-index within the cooldown | After `retry_after` |
| 429 | `rate_limited` | Abuse throttle | After `retry_after` |
| 502 | `llm_unavailable`, `embedding_unavailable`, `github_unavailable` | Upstream failed after retries | Yes |
| 503 | `service_unavailable` | Database down or shutting down | Yes |
| 503 | `github_rate_limited` | GitHub limit hit, with `retry_after` | After `retry_after` |
| 504 | `upstream_timeout` | Upstream exceeded its time limit | Yes |
| 500 | `internal_error` | Unexpected. Logged with the request ID. | Maybe |

Codes are stable. New codes may be added. Existing meanings do not change within v1. `429` and `503` also send the standard `Retry-After` header.

### 8.3 Safe retry guidance (for the frontend)
| Request type | Safe to retry automatically? |
|---|---|
| `GET` | Yes |
| `PUT feedback`, `DELETE`, `POST logout`, `POST /jobs/{id}/cancel` | Yes (idempotent in effect) |
| `POST /repos`, `/reindex`, `/guides`, `/jobs/{id}/retry` | Safe, because duplicates produce `repo_already_added` or `job_in_progress` instead of duplicate work. Still prefer manual retry. |
| `POST /conversations/{id}/messages` | **No.** Retry only through the user's explicit "Try again". |

---

## 9. Rate Limiting and Quotas

### 9.1 Business quotas (D11, DATABASE `usage_counters`)
| Limit | Default | Applies to | Counted when | Refund |
|---|---|---|---|---|
| Questions / user / day | 50 | `POST .../messages` | Accepted | Refunded if **no output was produced** (provider failure, early disconnect) |
| Anonymous questions / IP / day | 10 | Same, sample repo, anonymous | Accepted | Same |
| Global demo questions / day (optional) | Unset locally (`18` in prod Compose via `MAX_GLOBAL_QUESTIONS_PER_DAY`) | `POST .../messages` across all callers | Accepted | Same. Exceeding returns `429 quota_exceeded` (`details.limit = "global_question"`). |
| Guides / user / day | 5 | `POST .../guides` | Accepted | Refunded if the job fails permanently before producing any section |
| Repos / user | 3 | `POST /repos` | Counted from existing repos | Frees up on delete |
| Re-index | 1 per repo per hour | `POST .../reindex` | From the latest index job's creation time | None |
| Repo size | 2,000 files or 50 MB | `POST /repos`, indexing job | | |

- A signed-in user asking on the sample repo uses **their own** question quota.
- Day boundaries are **UTC**. `resets_at` is the next 00:00 UTC. Exceeding returns `429` with `details.limit`, `details.resets_at`, and `Retry-After`.
- Quota is reserved with an atomic counter update (no race between concurrent requests).

### 9.2 Abuse throttling (API-6, Proposed values, all configurable)
In-process limiter for the single-process MVP (ARCHITECTURE §8.4). Keyed by session user when signed in, otherwise by the salted IP hash. Over the limit → `429 rate_limited` with `Retry-After`.

| Bucket | Applies to | Default |
|---|---|---|
| auth | `/auth/*` | 20 / minute / IP |
| expensive | `POST /repos`, `/reindex`, `/guides`, `/conversations/{id}/messages`, `/jobs/{id}/retry` | 10 / minute / subject |
| general | everything else | 120 / minute / subject |

**Client IP** is taken from the proxy header only for the configured number of trusted proxy hops (`TRUSTED_PROXY_HOPS`). Raw IPs are never stored or logged by the application. If more than one API process is ever run, the limiter moves to shared storage (ARCHITECTURE §17).

---

## 10. External Integrations

### 10.1 GitHub (OAuth and REST)
Accessed only through the `GitHubClient` interface (ARCHITECTURE §3.1).

| Purpose | Operation | Caller |
|---|---|---|
| Sign-in | OAuth authorize redirect, code → token exchange, read public profile | API |
| Validate repo, size, visibility, default branch | Read repository metadata | API (at add time), worker |
| Pin the commit | Read the head commit SHA of the default branch | Worker |
| File content | Download the repository archive **at a fixed SHA** (one request, redirect to GitHub's archive host) | Worker |
| History | List commits (up to the cap). Read per-commit changed-file lists only within `GITHUB_MAX_COMMIT_DETAIL_CALLS`, then fall back to message-only commit chunks (ARCHITECTURE §10). | Worker |
| Issues and PRs | List issues and PRs (state `all`, sorted by last update, up to the cap, PRs identified by their marker in the list). Re-index uses "updated since" and conditional requests. | Worker |

**Rules:**
- **Authentication:** the user's stored token (decrypted only inside the client) for user-triggered work. `GITHUB_SERVER_TOKEN` only for the sample repo and CLI tasks. The API version header is pinned (`GITHUB_API_VERSION`).
- **Allowed hosts only:** GitHub's API, OAuth, and archive hosts. Redirects to any other host are refused.
- **Rate limits:** read the limit headers on every response. When remaining capacity is low or a primary or secondary limit is hit, pause until the reset time or `Retry-After`, then resume (PRD §10.3). Conditional requests (ETags) are used on re-index so unchanged data does not consume the limit.
- **Retries:** transient errors (timeouts, 5xx, secondary limits) retry with exponential backoff and jitter, bounded by `max_attempts`. Not-found, forbidden-repo, and validation errors fail fast.
- **Token problems:** a `401` for a user's token means it was revoked. The credential row is deleted, the job fails with `github_auth_failed`, and the UI asks the user to sign in again.
- **Repo vanished or turned private mid-job:** job fails with `repo_not_public` or `repo_not_found_on_github`. The previous index remains queryable.
- **Archive safety:** extraction rules in ARCHITECTURE §14 (path traversal, symlinks, size, count, time limits).
- **Incremental detection** does not depend on GitHub's file-comparison endpoint (which has size limits on large diffs): the new archive is re-chunked and unchanged chunks reuse their stored embeddings by content hash (API-9).

### 10.2 LLM provider
Through the `LLMClient` interface. The vendor is chosen per D5. Contract:
- **Operations:** streamed generation (answers) and non-streamed generation (guide sections, follow-up rewriting).
- **Timeouts:** connect timeout, time-to-first-token timeout, and an overall `LLM_TIMEOUT_SECONDS`.
- **Retries:** only **before the first token** (`LLM_MAX_RETRIES`, with backoff and jitter) on timeouts, 429, and 5xx. **Never retry mid-stream.** After a mid-stream failure, the client receives an `error` event with `partial: true`.
- **Failure results:** `llm_unavailable` / `upstream_timeout`, quota refunded if no output was produced.
- **Concurrency:** a global cap on simultaneous provider calls (`LLM_MAX_CONCURRENCY`) protects cost and rate limits. Excess requests wait briefly, then fail with `service_unavailable`.
- **Data sent:** the rewritten question, the last `MAX_THREAD_CONTEXT_MESSAGES` messages of the thread (D9), the retrieved chunk text, and the fixed instructions. **Never** the GitHub token, session data, usernames, IP, or anything about other users.

### 10.3 Embedding provider
Through the `EmbeddingClient` interface.
- **Batching:** up to `EMBED_BATCH_SIZE` texts per call, `EMBED_CONCURRENCY` calls in parallel. Inputs are bounded by `CHUNK_MAX_TOKENS`.
- **Retries:** 429, 5xx, and timeouts retry with backoff and jitter (`EMBED_MAX_RETRIES`). Job stage progress is checkpointed so a retry resumes rather than restarts.
- **Validation:** the returned vector dimension must equal `EMBEDDING_DIM`. A mismatch is a permanent error (`embedding_dimension_mismatch`) and stops the job.
- **Query time:** a failed query embedding returns `embedding_unavailable` (502), quota refunded.
- **Data sent:** chunk text and query text only.

### 10.4 Outbound call policy summary
| Service | Retried | Fails fast on | On exhaustion |
|---|---|---|---|
| GitHub | timeouts, 5xx, rate limits (wait) | 404, 401 (token), 403 (not accessible) | Job pauses or fails with a clear code. Previous index intact. |
| LLM | before first token only | 4xx validation, content refusal | `llm_unavailable`. Quota refunded if no output. |
| Embeddings | timeouts, 429, 5xx | dimension mismatch, 4xx | Job fails (resumable) or `embedding_unavailable` |

---

## 11. Webhooks

- **Inbound webhooks: none in MVP.** Webhook-based re-indexing is out of scope (PRD §11.2). Re-indexing is manual (J5). The GitHub OAuth callback is a user redirect, not a webhook, and is protected by the `state` check.
- **Outbound webhooks: none.**
- **If inbound GitHub webhooks are added later** (do not build now), the minimum verification contract is: read the **raw** request body, verify the HMAC signature header against a dedicated secret (`GITHUB_WEBHOOK_SECRET`) using constant-time comparison, reject on mismatch before parsing, deduplicate by delivery ID, ignore events for repos not in the database, and respond quickly while doing the work in a job. The endpoint would be unauthenticated by session and excluded from CSRF, with its own tight rate limit.

---

## 12. Environment Variables (API-relevant)

The complete list is in ARCHITECTURE §12 and is authoritative for names already defined there. **Secret** means: never in Git, never in client bundles, never in logs. Required variables are validated at startup, and the app refuses to start without them.

| Variable | Required | Secret | Used for |
|---|---|---|---|
| `APP_ENV`, `APP_BASE_URL`, `LOG_LEVEL` | Yes | No | Origin check, cookie flags, logging |
| `TRUSTED_PROXY_HOPS` | Yes | No | Correct client IP behind the proxy |
| `DATABASE_URL` | Yes | **Yes** | Database access (runtime role, not the migrator) |
| `SESSION_SECRET` | Yes | **Yes** | Signing the OAuth state cookie |
| `TOKEN_ENCRYPTION_KEY` | Yes | **Yes** | Encrypting GitHub tokens at rest |
| `IP_HASH_SALT` | Yes | **Yes** | Hashing client IPs |
| `GITHUB_OAUTH_CLIENT_ID` | Yes | No | OAuth login |
| `GITHUB_OAUTH_CLIENT_SECRET` | Yes | **Yes** | Token exchange (server only) |
| `GITHUB_OAUTH_REDIRECT_URL` | Yes | No | Exact-match OAuth callback |
| `GITHUB_SERVER_TOKEN` | For sample/CLI | **Yes** | Sample repo indexing |
| `GITHUB_API_VERSION` | Yes | No | Pinned API version header |
| `GITHUB_MAX_COMMIT_DETAIL_CALLS` | Yes | No | Rate-limit budget for per-commit calls |
| `LLM_PROVIDER`, `LLM_MODEL` | Yes | No | Provider selection |
| `LLM_API_KEY` | Yes | **Yes** | LLM calls |
| `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`, `LLM_MAX_CONCURRENCY` | Yes | No | Fault tolerance (§10.2) |
| `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `EMBEDDING_DIM` | Yes | No | Embeddings |
| `EMBEDDING_API_KEY` | Yes | **Yes** | Embedding calls |
| `EMBED_BATCH_SIZE`, `EMBED_CONCURRENCY`, `EMBED_MAX_RETRIES` | Yes | No | Embedding batching and retries |
| `MAX_THREAD_CONTEXT_MESSAGES` | Yes | No | Short conversation memory (D9) |
| `MAX_REPOS_PER_USER`, `MAX_QUESTIONS_PER_DAY`, `MAX_GUIDES_PER_DAY`, `MAX_ANON_QUESTIONS_PER_IP_PER_DAY`, `REINDEX_COOLDOWN_MINUTES` | Yes | No | Quotas (§9.1) |
| `MAX_SOURCE_FILES`, `MAX_SOURCE_MB`, `MAX_COMMITS`, `MAX_ISSUES_PRS` | Yes | No | Ingestion caps |
| `RATE_LIMIT_AUTH_PER_MIN`, `RATE_LIMIT_EXPENSIVE_PER_MIN`, `RATE_LIMIT_GENERAL_PER_MIN` | Yes | No | Abuse throttling (§9.2) |
| `MAX_REQUEST_BODY_KB` | Yes | No | Body limit (default 64) |
| `STREAM_KEEPALIVE_SECONDS`, `STREAM_MAX_SECONDS` | Yes | No | Streaming behavior |
| `SESSION_LIFETIME_HOURS`, `SESSION_IDLE_HOURS`, `ANON_SESSION_HOURS` | Yes | No | Session expiry |
| `ENABLE_API_DOCS` | No (default off in prod) | No | Interactive docs, development only |

**Frontend configuration:** the browser bundle receives no secrets and needs no provider keys. Its only configuration is non-secret and same-origin.

---

## 13. Fault Tolerance Summary

| Failure | API behavior |
|---|---|
| Database unavailable | `503 service_unavailable`. `/readyz` fails. No partial writes. |
| GitHub down or slow | Add-repo: `github_unavailable` 502. Jobs retry with backoff, then fail with a clear code. Previous index stays queryable. |
| GitHub rate limit | Jobs pause until reset and resume. Add-repo returns `github_rate_limited` with `retry_after`. |
| LLM down or slow | `llm_unavailable` / `upstream_timeout`. Quota refunded if no output. Conversation preserved. |
| Embedding down | Query: `embedding_unavailable`. Indexing: job retries then fails resumably. |
| Failure mid-stream | `error` event, partial text saved as `incomplete`. |
| Client disconnects mid-stream | Generation canceled, partial text saved as `incomplete`, quota refunded only if no output. |
| Worker dies mid-job | Lease expires, job is re-queued, resumes from the last checkpoint. Nothing half-published. |
| Duplicate or racing requests | Unique constraints and `409` codes prevent duplicate repos, duplicate active jobs, and overlapping answers. |
| Session expired | `401`, the UI redirects to sign-in and returns. |
| Stale cursor or deleted resource | `404` or `validation_error`, never a server error. |

---

## 14. Data Privacy and Secrets

### 14.1 Never returned to clients, in any response, log, or error
GitHub tokens (and their ciphertext), OAuth client secret, session cookie values or hashes, IP addresses or their hashes, provider API keys, embeddings, `content_hash`, retrieval traces, prompts and prompt versions, token usage and latency details, other users' IDs or data, and internal exception text.

### 14.2 What third parties receive
| Recipient | Receives | Does **not** receive |
|---|---|---|
| GitHub | OAuth exchange, API calls using the user's or server token, public repo identifiers | Questions, answers, any other user data |
| LLM provider | Question, short thread context, retrieved public repo text | Identity, tokens, IPs, other repos |
| Embedding provider | Chunk text and query text | Identity, tokens, IPs |
| Browser → GitHub CDN | Loads the user's avatar image directly from GitHub | |

The UI discloses what is sent to third-party AI providers (NFR-12).

### 14.3 Logging rules
- Log request ID, route template, status, latency, error code, and user ID. Do **not** log raw IPs, cookies, tokens, request or response bodies, or full prompts in production.
- Per-question diagnostics live on the message record as chunk IDs and scores (DATABASE §3.8), not in text logs.

### 14.4 Transport and browser safeguards
HTTPS only in production. `Secure`, `HttpOnly`, `SameSite=Lax` cookies. Standard security headers and a restrictive Content-Security-Policy (ARCHITECTURE §14). Rendering rules for untrusted model output (ARCHITECTURE §4.4) apply to every field that carries answer or guide text.

### 14.5 Authorization is server-side only
No client-side check, hidden control, or `capabilities` flag grants anything. Every endpoint re-checks identity and ownership (§3.3).

---

## 15. Requirement Traceability

| PRD area | Endpoints |
|---|---|
| F1 Auth | `/auth/*`, `/me` |
| F2 Ingestion, F7 Re-index | `POST /repos`, `/reindex`, `/jobs/*` |
| F5 Q&A | `/conversations/*`, `/citations/*`, `PUT /messages/{id}/feedback` |
| F6 Guides | `/repos/{id}/guides`, `/guides/*` |
| F8 Repo management | `GET /repos`, `GET/DELETE /repos/{id}` |
| F9 Inspector | `/repos/{id}/files`, `/files/chunks` |
| F11 Limits | `/usage`, quota errors, throttling |
| J6 Evaluator demo | `/sample`, sample-repo conversations, inspector, `/usage` |
| Empty states (PRD §10.2) | `/repos/{id}/starter-questions` |

---

## 16. Out of Scope for the API (do not build)
Public API keys or third-party clients, GraphQL, WebSockets, inbound or outbound webhooks, bulk export, admin endpoints, user-management endpoints, search endpoints separate from Q&A, conversation or message deletion, account deletion endpoint (a CLI task exists per DATABASE §10), multi-repo questions.

---

## 17. API Decisions (Approved)

All decisions below (`API-1` to `API-11`) are **approved** per `docs/DECISIONS.md` (`API-11` resolved).

| ID | Decision | Status / Approved Choice | Effect on earlier documents |
|---|---|---|---|
| API-1 | `GET /me` returns `200` with a null user instead of `401` when not signed in | **Approved** — Cleaner landing-page behavior | Refines ARCHITECTURE §9 |
| API-2 | Added or renamed endpoints: `POST /jobs/{id}/retry` (needed by the Retry action in PRD §10.3), `GET /repos/{id}/starter-questions` (PRD §10.2), `GET /citations/{id}` (renamed from `/citations/{id}/source`) | **Approved** | Update ARCHITECTURE §9 endpoint table |
| API-3 | Feedback uses `PUT` (idempotent upsert), not `POST` | **Approved** — One rating per message | Refines ARCHITECTURE §9 |
| API-4 | Answers stream as server-sent events over the POST response. One in-flight answer per conversation. | **Approved** — No WebSocket | None |
| API-5 | CSRF: required custom header plus Origin match, on top of SameSite | **Approved** | Concretizes ARCHITECTURE §8.2 |
| API-6 | Abuse throttle defaults (20/10/120 per minute by bucket) | **Approved** — Default numbers | Fills a gap in ARCHITECTURE §8.4 |
| API-7 | Starter questions built from templates and repo structure, no model call, no storage | **Approved** — Cheaper and deterministic | None |
| API-8 | Citation marker format `[n]`, server-built GitHub URLs, snippet fetched on demand | **Approved** | None |
| API-9 | Incremental re-index does not rely on GitHub's compare endpoint. It re-chunks the new archive and reuses embeddings by content hash. | **Approved** — More robust, same result as a full index (success criterion 10) | Refines ARCHITECTURE §5.2 |
| API-10 | Error status split: `409 repo_limit_reached` (no timed reset) versus `429` for time-based limits | **Approved** | None |
| API-11 | Implements DB-11 (inspector readable on the sample repo by anyone). | **Resolved / Approved** (follows DB-11) | Update ARCHITECTURE §8.3 rule 5 and PRD §7 |
