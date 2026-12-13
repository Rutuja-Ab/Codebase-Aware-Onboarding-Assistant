# Phase 11: Usage Limits and Abuse Throttling

**Mode:** `PAIR` (per [LEARNING_PATH.md](../LEARNING_PATH.md) §2)  
**Scope:** Phase 11 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`FR-11.1`–`FR-11.3`, `NFR-13`, `API.md` §5, §7.8, §9.1–§9.2, `DATABASE.md` §3.12, §9.4, §10).

---

## 1. Concept Brief

- **Business quotas vs. abuse throttling:** Business quotas (`50` questions/user/day, `10` anonymous sample questions/IP/day, `5` guides/user/day, `3` repos/user, `1` re-index/hour) are durable product limits backed by Postgres (`usage_counters`, `repositories`, `jobs`), while abuse throttling is a short-window per-minute sliding limiter (`20` auth, `10` expensive, `120` general/min) executed early in the middleware pipeline.
- **Atomic reserve & safe refund (`DATABASE.md` §9.4):** Concurrent calls reserve a daily quota slot via one atomic PostgreSQL `INSERT ... ON CONFLICT DO UPDATE ... WHERE count < :limit`, preventing race conditions; provider failures before output decrement atomically floored at `0` (`GREATEST(count - 1, 0)`).
- **Privacy-preserving IP hashing (`DATABASE.md` §10):** Anonymous callers extract the client IP respecting `TRUSTED_PROXY_HOPS` (`X-Forwarded-For`) and hash it with `IP_HASH_SALT` (`SHA-256`) so raw client IPs are never stored or returned.

---

## 2. What Was Built

1. **Enums, ORM model & Alembic migration `0003`:**
   - Added `UsageSubjectType` and `UsageLimitType` in [`models/enums.py`](../../backend/app/models/enums.py).
   - Added [`models/usage_counter.py`](../../backend/app/models/usage_counter.py) and [`0003_usage_counters.py`](../../backend/app/db/migrations/versions/0003_usage_counters.py).
2. **Trusted-proxy IP hashing, repositories & quota service:**
   - [`core/security.py`](../../backend/app/core/security.py): `extract_client_ip()`, `hash_client_ip()`.
   - [`repositories/usage.py`](../../backend/app/repositories/usage.py): atomic `reserve_usage_counter()`, `refund_usage_counter()`, `get_usage_counts_for_day()`, `purge_old_usage_counters()`.
   - `count_repositories_for_owner()` in [`repositories/repositories.py`](../../backend/app/repositories/repositories.py) and `get_latest_index_job_created_at()` in [`repositories/jobs.py`](../../backend/app/repositories/jobs.py).
   - [`services/usage/service.py`](../../backend/app/services/usage/service.py): `utc_day_bounds()`, `reserve_daily_quota()`, `refund_daily_quota()`, `check_repo_limit()` (`409 repo_limit_reached`), `check_reindex_cooldown()` (`429 reindex_cooldown`), `get_usage_summary()`.
3. **Abuse throttle & `GET /api/v1/usage`:**
   - [`core/ratelimit.py`](../../backend/app/core/ratelimit.py): `RateLimitBucket`, `classify_rate_limit_bucket()`, `SlidingWindowRateLimiter`.
   - [`core/middleware.py`](../../backend/app/core/middleware.py) & [`main.py`](../../backend/app/main.py): wired `check_abuse_throttle` right after body-size checks (`429 rate_limited` + `Retry-After`).
   - [`schemas/usage.py`](../../backend/app/schemas/usage.py) & [`api/usage.py`](../../backend/app/api/usage.py): `GET /api/v1/usage`.
4. **Tests:**
   - [`integration/test_usage_quotas.py`](../../backend/tests/integration/test_usage_quotas.py) (8-thread concurrency race, refund floor, UTC rollover, repo limit, re-index cooldown).
   - [`security/test_rate_limit.py`](../../backend/tests/security/test_rate_limit.py) (proxy hop extraction, raw IP non-storage, `/usage` anon vs signed-in, `429 rate_limited` + `Retry-After`).

---

## 3. Commands to Run

```powershell
cd backend
python -m alembic upgrade head
python -m pytest tests/integration/test_usage_quotas.py tests/security/test_rate_limit.py -v
python -m pytest tests -v
```

---

## 4. Explain-Back Quiz

Answer in your own words to mark **Phase 11** done:
1. **Why reserve quota atomically with `INSERT ... ON CONFLICT DO UPDATE ... WHERE count < limit` instead of reading `count` first in Python and updating separately?**
2. **Why does `repo_limit_reached` return `409` instead of `429`, and why is `X-Forwarded-For` trimmed using `TRUSTED_PROXY_HOPS`?**
