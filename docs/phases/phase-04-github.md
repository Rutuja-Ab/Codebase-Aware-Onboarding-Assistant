# Phase 4: GitHub Ingestion & Safe Archive Extraction (Lean)

**Mode:** `PAIR`  
**Scope:** Lean Phase 4 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`FR-2.1`–`FR-2.6`, `D3`, `D7`, `NFR-7`, `NFR-8`, `ARCHITECTURE.md` §14). Metadata, head SHA, archive download with safe extraction, file filter, and size caps—skipping commits, issues, and PRs for now.

---

## 1. Concept Brief

- **SSRF prevention (parse, never fetch directly):** User-supplied URLs are parsed strictly into `(owner, name)` and discarded; all HTTP calls go only to allowlisted GitHub hosts (`api.github.com`, `codeload.github.com`, etc.), with manual redirect host checks and `Authorization` stripped off `api.github.com`.
- **Archive download at a fixed SHA:** Downloading one tarball pinned to `head_sha` replaces thousands of per-file API calls and ensures every extracted file belongs to one immutable commit.
- **Safe extraction:** Untrusted tarballs are checked member-by-member to reject symlinks, hardlinks, `..` traversal, and decompression bombs (counting actual uncompressed bytes read).

---

## 2. What Was Built

1. **GitHub URL parser ([`github_url.py`](../../backend/app/services/ingestion/github_url.py)):** `parse_github_repo_url()` extracts validated `(owner, name)` from `github.com` URLs only and rejects non-GitHub hosts, credentials, ports, query strings, and invalid names (`REPO_URL_INVALID`).
2. **Real `GitHubClient` ([`providers/github/http.py`](../../backend/app/providers/github/http.py)):** `HttpGitHubClient` (`httpx.Client`) pins `X-GitHub-Api-Version`, fetches public repo metadata + `head_sha`, streams tarballs with manual allowlisted-host redirect verification and byte caps, and maps `404`/`401`/`403`/`429`/`5xx`/timeouts to `PermanentProviderError` or `TransientProviderError` (with `Retry-After`). Also moved `httpx` to main dependencies in [`pyproject.toml`](../../backend/pyproject.toml).
3. **Safe extraction ([`archive.py`](../../backend/app/services/ingestion/archive.py)):** `safe_extract_tarball()` skips harmless GitHub PAX headers, rejects symlinks/hardlinks/special files and path traversal, enforces per-file, total-byte, entry-count, and time caps, and unwraps GitHub's single top-level `<owner>-<repo>-<sha>/` folder.
4. **File filter & fetch orchestrator ([`file_filter.py`](../../backend/app/services/ingestion/file_filter.py), [`fetch.py`](../../backend/app/services/ingestion/fetch.py)):** `collect_source_files()` skips dependencies, build output, lockfiles, minified assets, and binaries/non-UTF-8 files and enforces `MAX_SOURCE_FILES` / `MAX_SOURCE_MB` (`REPO_TOO_LARGE`). `fetch_repository_files()` runs the stage in a `TemporaryDirectory` so temp files are always deleted on success and failure (`A9`).
5. **Tests:** Added offline mocked-HTTP + filtering + cleanup tests in [`unit/test_github_ingestion.py`](../../backend/tests/unit/test_github_ingestion.py) and SSRF + malicious-archive attack tests in [`security/test_ingestion_security.py`](../../backend/tests/security/test_ingestion_security.py).

---

## 3. Commands to Run

1. **Run unit and security tests** (offline, no Docker needed):
   ```powershell
   python -m pytest backend/tests/unit backend/tests/security -v
   ```
2. **Run the full test suite (unit + security + Postgres integration):**
   ```powershell
   $env:DATABASE_URL="postgresql://rag:rag_dev_password@localhost:5433/rag"
   python -m pytest backend/tests -v
   ```
   Expected: `56 passed` (`33` unit + `18` security + `5` integration).

---

## 4. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words before starting Phase 5:
1. Why never fetch the user's URL directly?
2. What can a malicious archive do?
