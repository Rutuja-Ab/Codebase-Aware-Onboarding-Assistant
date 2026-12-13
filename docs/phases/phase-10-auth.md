# Phase 10: Authentication, Sessions, and Request Security

**Mode:** `YOU` (authorization helpers & cross-user `404` integration tests) + `PAIR` (migration `0002`, AES-256-GCM encryption, session service, CSRF/body middleware, OAuth routes, security suite)  
**Scope:** Phase 10 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`FR-1.1`–`FR-1.3`, `NFR-9`, `NFR-10`, `API.md` §2–§3 & §6, `DATABASE.md` §3.2–§3.3).

---

## 1. Concept Brief

- **Cookie sessions + hashed storage (`DATABASE.md` §3.3):** The browser holds only an opaque random token in an `HttpOnly`, `SameSite=Lax` (`Secure` in `prod`) cookie; Postgres stores only its SHA-256 `token_hash` so a DB leak never yields usable sessions, and sign-in always creates a fresh session ID to block session fixation.
- **Encrypted GitHub tokens (`DATABASE.md` §3.2):** GitHub OAuth tokens are stored in `github_credentials`, separate from `users`, encrypted at rest with **AES-256-GCM** (`cryptography`) and a `key_version` column for rotation, decrypted only in memory.
- **CSRF + OAuth `state` (`API.md` §3.2, §6):** State-changing endpoints (`POST`/`PUT`/`PATCH`/`DELETE`) enforce both `X-Requested-By: web-app` and a matching `Origin` (`403 csrf_failed`), while OAuth `GET` redirects verify a signed, expiring `state` cookie and single-slash relative `return_to` path.
- **Repository-layer authorization (`404` rule):** All ownership checks take `CallerIdentity` and return `404 not_found` (never `403`) on inaccessible resources to prevent ID enumeration.

---

## 2. What Was Built

1. **Models & Alembic migration `0002` (`PAIR`):**
   - [`models/github_credential.py`](../../backend/app/models/github_credential.py) & [`models/session.py`](../../backend/app/models/session.py)
   - [`0002_auth_sessions_and_tokens.py`](../../backend/app/db/migrations/versions/0002_auth_sessions_and_tokens.py) (`sessions`, `github_credentials`, `sessions_token_uk`, `sessions_expires`)
   - Added `cryptography>=43.0.0,<47.0.0` to [`backend/pyproject.toml`](../../backend/pyproject.toml).
2. **Cryptographic primitives, repositories & session service (`PAIR`):**
   - [`core/security.py`](../../backend/app/core/security.py): opaque token generator/hasher, `TokenEncryptor` (`AESGCM` + `key_version`), `validate_return_to()`, `sign_oauth_state()`, `verify_oauth_state_cookie()`.
   - [`repositories/credentials.py`](../../backend/app/repositories/credentials.py), [`repositories/sessions.py`](../../backend/app/repositories/sessions.py), and [`services/auth/sessions.py`](../../backend/app/services/auth/sessions.py).
3. **Authorization pattern (`YOU`):**
   - [`services/auth/identity.py`](../../backend/app/services/auth/identity.py): `CallerIdentity`, `require_authenticated_user`, `require_session`, `authorize_repo_read`, `authorize_repo_owner`, `authorize_job_owner`.
   - `get_published_chunk_for_caller()` in [`repositories/chunks.py`](../../backend/app/repositories/chunks.py).
   - [`integration/test_authorization.py`](../../backend/tests/integration/test_authorization.py) (cross-user `404`, anonymous vs sample repo rules).
4. **CSRF middleware, GitHub OAuth & endpoints (`PAIR`):**
   - [`core/middleware.py`](../../backend/app/core/middleware.py): body-size limit (`413`), CSRF verification (`403 csrf_failed`), security headers.
   - [`providers/github/oauth.py`](../../backend/app/providers/github/oauth.py): `GitHubOAuthClient`, `FakeGitHubOAuthClient`, `HttpGitHubOAuthClient`.
   - [`api/dependencies.py`](../../backend/app/api/dependencies.py), [`schemas/auth.py`](../../backend/app/schemas/auth.py), [`api/auth.py`](../../backend/app/api/auth.py) (`/api/v1/auth/github/login`, `/callback`, `/logout`, `/api/v1/me`), wired into [`main.py`](../../backend/app/main.py).
5. **Security & unit tests (`PAIR`):**
   - [`unit/test_security_and_sessions.py`](../../backend/tests/unit/test_security_and_sessions.py) and [`security/test_auth_security.py`](../../backend/tests/security/test_auth_security.py).

---

## 3. Commands to Run

```powershell
cd backend
python -m alembic upgrade head
python -m pytest tests/unit/test_security_and_sessions.py tests/integration/test_authorization.py tests/security/test_auth_security.py -v
python -m pytest tests -v
```

---

## 4. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words to mark **Phase 10** done:
1. **Why store only a hash of the session token?**
2. **Why does a non-owner get "not found" (`404`) instead of "forbidden" (`403`)?**
