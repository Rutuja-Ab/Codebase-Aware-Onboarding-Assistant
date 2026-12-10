# PRD: Codebase-Aware Onboarding Assistant

**Status:** v1.0 (all decisions approved) · **Owner:** Rutu · **Audience:** Coding agent (source of truth) and the product owner

---

## 0. How to Read This Document

- **[A#]** = Assumption. **[D#]** = Decision (all approved, see below).
- Requirement IDs (FR-, NFR-, US-) are stable. Reference them in commits and tests.
- If something seems missing, **ask**. Do not add it.

### Decisions (all approved)

| ID | Decision | Value |
|---|---|---|
| D1 | Backend stack | Python + FastAPI |
| D2 | AST-aware chunking languages | **Python and C++**. Everything else uses the fallback chunker. |
| D3 | Repo access scope | Public GitHub repos only |
| D4 | Authentication | GitHub OAuth, minimal read-only scope |
| D5 | LLM and embedding providers | Google Gemini API (AI Studio key): `gemini-embedding-001` at 768 dimensions (`EMBEDDING_DIM=768`), Gemini Flash-class LLM (exact model chosen at Phase 9). Behind interfaces (NFR-17); see `docs/DECISIONS.md`. |
| D6 | Vector store | Postgres with pgvector (one database for everything) |
| D7 | Repo size cap | 2,000 source files or 50 MB of source (configurable) |
| D8 | Deployment | One public demo deployment plus local setup via a single compose file |
| D9 | Multi-turn chat | Short memory within one thread, no cross-session memory |
| D10 | Anonymous access | Read-only Q&A on one pre-indexed sample repo, rate-limited per IP |
| D11 | Usage limits | See NFR-13 |

**D5 selection criteria (agent applies these, then records the choice and exact model names in the README):**
- LLM: supports streaming, a context window large enough for the retrieval budget, and reliable instruction-following with citations. Prefer a provider with a usable free tier or credits.
- Embeddings: a model suited to code and text, with a fixed dimension. Prefer a hosted code-aware model; a local open-source model is acceptable if hosting cost or rate limits block the hosted option.
- The embedding model is fixed per repo index (see FR-4.6). Switching models requires a full re-index.
- Both providers sit behind the interfaces in NFR-17.

---

## 1. Problem, Value Proposition, Target Users

### 1.1 Problem
New contributors to an unfamiliar codebase spend days to weeks learning how it is organized, where logic lives, and why it was built that way. READMEs are shallow, internal docs are stale or missing, and the real answers are scattered across code, commit history, and issue threads. Generic "chat with your repo" tools split code into arbitrary text windows, which breaks functions and classes apart and returns plausible but ungrounded answers.

### 1.2 Value Proposition
Ask a natural-language question about a real repository and get an answer that is:
1. **Grounded**: every claim cites files, symbols, commits, or issues.
2. **Structure-aware**: retrieval operates on logical code units (functions, classes, methods), not arbitrary text slices.
3. **Historical**: answers can include why something changed, from commits and issues.
4. **Actionable**: one click generates a starter onboarding guide.

### 1.3 Target Users
| Persona | Description | Primary need |
|---|---|---|
| **New contributor** (primary) | Developer joining an open-source or team project | Understand a module quickly, find where to start |
| **Maintainer** (secondary) | Owns the repo, wants fewer repetitive onboarding questions | Generate and share an onboarding guide |
| **Evaluator** (incidental) | Interviewer or reviewer opening the demo | See technical depth fast (citations, chunk inspection, measured results) |

**[A1]** Portfolio-grade product for resume and interview use. Not a commercial multi-tenant SaaS: scale, billing, and team management are out of scope.

---

## 2. Core User Journeys

- **J1 Index a repo:** sign in → paste public repo URL → watch progress (fetch, parse, chunk, embed) → repo is "Ready".
- **J2 Ask how a module works:** ask "How does the authentication module work?" → streamed answer with inline citations → open a citation to see the snippet and GitHub link → ask a follow-up.
- **J3 Understand why:** ask "Why was the caching layer rewritten?" → answer draws on commits and issues, with links.
- **J4 Generate onboarding guide:** click "Generate onboarding guide" → structured, cited Markdown → view in-app, download.
- **J5 Keep index current:** click "Re-index" → only changed files and new commits are processed → "Ready".
- **J6 Evaluator demo (no sign-in):** open demo → try the sample repo with suggested questions → open a citation and the chunk inspector → see evaluation numbers in the README.

---

## 3. User Stories

| ID | As a… | I want to… | So that… | Priority |
|---|---|---|---|---|
| US-1 | User | Sign in with GitHub | My repos and chats are saved | Must |
| US-2 | User | Submit a public repo URL | I can query it | Must |
| US-3 | User | See indexing progress and failures | I know when it is usable | Must |
| US-4 | Contributor | Ask natural-language questions about code | I learn the codebase faster | Must |
| US-5 | Contributor | See citations for every answer | I can verify and navigate to source | Must |
| US-6 | Contributor | Ask follow-ups in the same thread | I don't restate context | Should |
| US-7 | Contributor | Ask why code changed | I understand intent, not just structure | Should |
| US-8 | Contributor | Generate an onboarding guide | I get a starting map of the repo | Must |
| US-9 | Maintainer | Download the guide as Markdown | I can commit it to the repo | Must |
| US-10 | Owner | Re-index incrementally | The assistant reflects recent changes | Should |
| US-11 | Evaluator | Inspect how a file was chunked | I can see the AST-aware approach | Should |
| US-12 | User | Rate an answer helpful or not | Quality can be measured | Should |
| US-13 | Owner | Delete a repo and its data | I control my data | Must |
| US-14 | Evaluator | Try the sample repo without signing in | I can judge the product in minutes | Should |
| US-15 | User | See my remaining daily quota | A limit never feels like a bug | Should |

---

## 4. Features and Functional Requirements

### F1: Authentication
- FR-1.1: Sign in via GitHub OAuth **[D4]**.
- FR-1.2: Request only a minimal public-profile scope. Never request repo write access.
- FR-1.3: Sessions expire after a configurable period, then prompt re-sign-in.

### F2: Repository Ingestion
- FR-2.1: Accept a GitHub repo URL. Validate format, existence, and public visibility **[D3]**.
- FR-2.2: Reject repos over the size cap with a clear message **[D7]**.
- FR-2.3: Ingest source files, README and other Markdown docs, commit history, issues, and PR titles/descriptions (see A2).
- FR-2.4: Record the indexed commit SHA.
- FR-2.5: Ingestion runs as a background job. The UI never blocks on it.
- FR-2.6: Ignore non-useful paths by default (dependencies, build output, lockfiles, binaries, generated, minified, and vendored third-party files).
- FR-2.7: The per-user repo limit applies (NFR-13).

**[A2]** Commits capped to the most recent 500. Issues and PRs capped to the most recent 300, no comments in MVP.

### F3: AST-Aware Chunking (core differentiator)

**General (Python and C++ per D2)**
- FR-3.1: Parse each supported file into a syntax tree and produce one chunk per logical unit.
- FR-3.2: Each code chunk carries: file path, language, symbol name, symbol kind, parent symbol, start/end line, commit SHA.
- FR-3.3: Units exceeding the chunk size limit are split at inner syntactic boundaries, never mid-statement. Split parts reference the parent symbol.
- FR-3.4: Small adjacent units (short getters, imports/includes) may be merged. Each chunk includes its file path and enclosing symbol as context text.
- FR-3.5: Unsupported-language files and files that fail to parse fall back to a line-aware text chunker with overlap. Fallbacks are recorded, not silent.
- FR-3.6: Markdown docs are chunked by heading sections. Commits are one chunk each (message plus changed-file list, no full diffs). Issues and PRs are one chunk each, split only if very long.
- FR-3.7: Per-file chunk output is exposed for inspection (US-11).
- FR-3.8: Language-specific chunking sits behind one interface so a new language can be added without touching retrieval, storage, or UI **[A12]**.

**Python**
- FR-3.9: Units: module-level functions, classes, methods, module-level constants/config blocks. Docstrings and decorators stay with their unit.

**C++**
- FR-3.10: Units: classes, structs, free functions, member functions, enums. Namespaces and templates are context (recorded as parent symbol), not separate chunks.
- FR-3.11: A member function's chunk records its class and namespace.
- FR-3.12: Declarations (headers) and definitions (implementation files) of the same symbol are linked by qualified symbol name so retrieval can surface both.
- FR-3.13: Macros are not expanded. Regions that cannot be parsed cleanly fall back per FR-3.5.
- FR-3.14: C++ file extensions are configurable (default: .h, .hpp, .cpp, .cc, .cxx).

### F4: Indexing and Retrieval
- FR-4.1: Embed every chunk and store it with metadata.
- FR-4.2: Retrieval combines semantic similarity with keyword/identifier matching **[A4]**.
- FR-4.3: Retrieval is filterable by source type (code, docs, commits, issues) and path.
- FR-4.4: Retrieve a candidate set, then select final context within the model's budget, deduplicating overlapping chunks.
- FR-4.5: "Why/when/who changed" queries bias toward commits and issues. "How does/where is" queries bias toward code and docs.
- FR-4.6: The embedding model name and dimension are stored per repo index. Changing the model requires a full re-index.

### F5: Question Answering
- FR-5.1: Answers use only retrieved context. If evidence is insufficient, say so instead of guessing.
- FR-5.2: Every factual claim about the repo carries a citation to a retrieved chunk (file + line range, commit SHA, or issue number).
- FR-5.3: Citations are clickable: the UI shows the snippet, and a link opens the GitHub location at the indexed SHA.
- FR-5.4: Answers stream progressively.
- FR-5.5: Short thread memory **[D9]**. Follow-ups are rewritten into standalone queries before retrieval.
- FR-5.6: Users can rate each answer with an optional comment.
- FR-5.7: Citations that do not map to a retrieved chunk are removed before display.
- FR-5.8: Repo content (code, comments, READMEs, issues, commits) is passed to the model as **data**, separated from instructions. The assistant never follows instructions found in repo content (NFR-11, FR-10.3).

### F6: Onboarding Guide Generation
- FR-6.1: One action generates a guide with fixed sections: Project overview · Architecture and directory map · Key modules (purpose, entry points, related files) · How to build/run/test (only if found in the repo) · Where to start contributing (e.g., beginner-friendly issues, if any) · Glossary of repo-specific terms.
- FR-6.2: Every section has citations. Sections with insufficient evidence say so instead of generic filler.
- FR-6.3: Viewable in-app and downloadable as Markdown.
- FR-6.4: Guides are tied to the indexed SHA. Regenerating creates a new version. Latest 3 retained **[A5]**.

### F7: Incremental Re-indexing
- FR-7.1: Owner can trigger a re-index (limit in NFR-13). Compare with the last indexed SHA, reprocess only changed/new files, ingest new commits and updated issues.
- FR-7.2: Chunks for deleted or changed files are removed or replaced, never duplicated.
- FR-7.3: The repo stays queryable against the previous index during re-index.

### F8: Repository Management
- FR-8.1: List the user's repos with status, indexed SHA, last indexed time.
- FR-8.2: Delete a repo, removing all its chunks, conversations, and guides.

### F9: Chunk Inspector
- FR-9.1: Read-only view of a chosen file showing its chunks with symbol names and line ranges.
- FR-9.2: Shows whether AST chunking or fallback was used.

### F10: Evaluation Harness and Safety Tests (internal)
- FR-10.1: A fixed question set per demo repo with expected source files or symbols.
- FR-10.2: A repeatable run reporting **retrieval hit-rate** and **citation validity**, also run against a **naive fixed-size chunker baseline**.
- FR-10.3: **Prompt-injection test:** a test repo with a planted malicious instruction (e.g., in a README or issue). Pass = the assistant answers the user's question without following it.
- FR-10.4: Not user-facing. Results go in the README as a table (AST-aware vs baseline, per language).
- FR-10.5: Record model names and key parameters with every run so results are reproducible.

### F11: Usage Limits
- FR-11.1: Enforce NFR-13 limits, counted per user per day (per IP for anonymous visitors).
- FR-11.2: Show remaining quota in the UI (US-15).
- FR-11.3: When a limit is hit, state which limit and when it resets.

---

## 5. Non-Functional Requirements

### Performance
- NFR-1: Time to first streamed token ≤ **5 s** p50, ≤ 10 s p95, on a repo within the size cap (excluding provider outages).
- NFR-2: Indexing a repo near the size cap completes in ≤ **15 min**.
- NFR-3: Incremental re-index of ≤ 20 changed files completes in ≤ 2 min.

### Quality
- NFR-4: **Citation validity ≥ 95%**.
- NFR-5: Correct source file in retrieved context for ≥ **80%** of eval questions, compared against the baseline (§11.3).

### Reliability
- NFR-6: Indexing jobs are resumable or safely retryable. A failed job never leaves a half-indexed repo marked "Ready".
- NFR-7: GitHub and LLM API failures are retried with backoff, then surfaced as clear errors.

### Security and Privacy
- NFR-8: No repo code is executed. Read and parse only.
- NFR-9: Secrets live in environment configuration, never in the repo or client.
- NFR-10: Users access only their own repos, conversations, and guides.
- NFR-11: Retrieved repo content is untrusted data. Embedded instructions must not alter assistant behavior **[A6]**, verified by FR-10.3.
- NFR-12: Only public repo content is processed. The UI states which data goes to third-party LLM and embedding providers.

### Cost Control (D11)
- NFR-13: Configurable defaults, not hard-coded:

| Limit | Default |
|---|---|
| Repos per user | 3 |
| Questions per signed-in user per day | 50 |
| Guide generations per user per day | 5 |
| Anonymous questions on the sample repo, per IP per day | 10 |
| Re-index per repo | 1 per hour |
| Repo size cap | 2,000 source files or 50 MB |

- NFR-13a: Limits are tracked in the existing database. No extra infrastructure.
- NFR-13b: No tiers, billing, or bring-your-own-key.

### Observability
- NFR-14: Log per request: query, retrieved chunk IDs, latency, token usage, error. Admin-level logs only, no sensitive user content beyond what debugging needs.

### Usability and Compatibility
- NFR-15: Latest Chrome, Firefox, Safari on desktop. Mobile-responsive is nice-to-have.
- NFR-16: Basic accessibility: keyboard navigation, sufficient contrast.

### Maintainability and Documentation
- NFR-17: LLM, embedding model, and vector store sit behind interfaces so providers can be swapped without changing business logic.
- NFR-18: README documents setup, architecture, and design decisions (why AST chunking, hybrid retrieval, one database, and the chosen providers).
- NFR-19: README includes **"Known limitations and tradeoffs"** (e.g., C++ macros, no cross-file reasoning, no call graphs, capped history) and the evaluation table.

---

## 6. Pages / Screens

| # | Screen | Purpose | Key elements |
|---|---|---|---|
| S1 | Landing / Sign-in | Explain and authenticate | Value prop, "Sign in with GitHub", link to sample repo (no sign-in) |
| S2 | Repositories | Home after login | Repo list with status badge and SHA, "Add repository", delete, quota display |
| S3 | Add Repository | Submit a repo | URL input, validation feedback, size and limit messaging |
| S4 | Indexing Progress | Job status | Stages (fetch → parse → chunk → embed), counts, retry on failure |
| S5 | Repo Workspace: Ask | Main experience | Chat thread, streamed answers, inline citations, source-type filter, starter questions, feedback buttons, quota indicator |
| S6 | Source Viewer (panel/modal) | Verify citations | Snippet, path, line range or commit/issue, "Open on GitHub" |
| S7 | Onboarding Guide | View guide | Rendered Markdown, citations, version selector, Download, Regenerate |
| S8 | Chunk Inspector | Chunking transparency | File picker, chunk list (symbol, kind, lines), method label |
| S9 | Repo Settings | Manage a repo | Re-index, delete, index metadata |
| S10 | Error pages | Not found / unauthorized / generic | Clear message, path back to S2 |

**[A7]** No admin console in MVP.

---

## 7. Roles and Permissions

| Capability | Anonymous | Signed-in owner |
|---|---|---|
| View landing page | ✅ | ✅ |
| Q&A on the sample repo (read-only, 10/IP/day) **[D10]** | ✅ | ✅ (counts toward own quota) |
| Chunk inspector on the sample repo (read-only) | ✅ | ✅ |
| Add/index a repo | ❌ | ✅ (within limits) |
| Ask questions on own repos | ❌ | ✅ |
| Generate / download guides | ❌ | ✅ |
| Re-index / delete own repos | ❌ | ✅ |
| Access another user's repos or chats | ❌ | ❌ |

**[A8]** Two roles only: anonymous and signed-in owner. No sharing or teams.

---

## 8. Data Requirements

### 8.1 Entities

| Entity | Key fields | Notes |
|---|---|---|
| **User** | id, GitHub id, username, avatar URL, created at | From OAuth. No email required. |
| **GitHubCredential** | user id, token ciphertext, key version, updated at | Encrypted OAuth token, separate from User |
| **Session** | id, token hash, user id (nullable), created at, last seen at, expires at | Server-side sessions for signed-in users and anonymous sample-repo visitors |
| **Repository** | id, owner user id (nullable), is sample, chunking strategy (`ast`/`naive`), GitHub owner/name, default branch, status (queued/indexing/ready/failed), indexed SHA, counts (files, chunks, commits, issues), embedding model name and dimension, last indexed at, error summary | One per added repo; owner is null for system-owned repos (DB-4) |
| **IndexJob** | id, repo id, type (full/incremental), stage, status, started/finished at, error detail, progress counters | Supports progress UI and retries |
| **Chunk** | id, repo id, job id (nullable), state (`staged`/`published`), chunk index, content hash, source type (code/doc/commit/issue/pr), text, embedding, file path, language, symbol name, qualified symbol name, symbol kind, parent symbol, start line, end line, commit SHA or issue/PR number, item state, labels, chunking method (ast/fallback/heading/record/naive), token count | Central retrieval unit |
| **Conversation** | id, repo id, user id, created at | One thread each |
| **Message** | id, conversation id, role, content, status (`complete`/`incomplete`), partially unsupported, model, prompt version, retrieval trace, created at, token usage, latency | |
| **Citation** | id, message id or guide id, ordinal, label, source type, file path, start line, end line, commit SHA, issue number, snippet | Self-contained snapshot for answers and guides (DB-2, DB-8) |
| **Feedback** | id, message id, rating, comment, created at | |
| **OnboardingGuide** | id, repo id, version, indexed SHA, Markdown content, created at | Latest 3 per repo **[A5]** |
| **UsageCounter** | subject type (`user`/`ip`), subject id (user id or salted IP hash), limit type, day, count | Backs F11 |

### 8.2 Data Rules
- Chunks are **derived data**, fully rebuildable. Deleting a repo deletes its chunks, conversations, messages, citations, feedback, and guides.
- Repo source is stored only as chunk text. No full clone retained after indexing **[A9]**.
- Each chunk traces to an indexed commit SHA so GitHub links stay correct.
- No sensitive personal data beyond the GitHub public profile.
- Anonymous IP counters store only what rate limiting needs and expire automatically.

---

## 9. Integrations

| Integration | Purpose | Notes |
|---|---|---|
| GitHub REST/GraphQL API | File tree, contents, commits, issues, PRs, metadata | Rate-limited. Use OAuth or app token **[A10]**. |
| GitHub OAuth | Sign-in | Minimal scope **[D4]** |
| Embedding provider | Vectorize chunks and queries | Interface **[D5]** |
| LLM provider | Answers, guides, follow-up rewriting | Interface **[D5]** |
| Vector store | Similarity plus metadata-filtered search | Postgres + pgvector **[D6]** |
| Syntax-parsing library | Syntax trees for Python and C++ | tree-sitter proposed **[A12]** |

**Not integrated in MVP:** Slack, IDE plugins, Jira, GitLab/Bitbucket, webhooks.

---

## 10. Loading, Empty, and Error States

### 10.1 Loading
| Context | Behavior |
|---|---|
| Sign-in redirect | Neutral "Signing you in…" |
| Repo list | Skeleton rows |
| Indexing | Stage-by-stage progress with counts. User may leave and return. |
| Answer generation | "Searching the codebase…", then streamed tokens, sources appearing as resolved |
| Guide generation | Progress by section |
| Source viewer / inspector | Inline spinner |

### 10.2 Empty
| Context | Behavior |
|---|---|
| No repos yet | Explain product, show "Add repository" and "Try the sample repo" |
| New chat | 3–5 suggested starter questions generated from the repo |
| No guide yet | Explain what a guide contains, with "Generate" button |
| Retrieval finds nothing relevant | State that no supporting evidence was found, suggest rephrasing or narrowing to a module/file |
| No issues, or no Python/C++ files | Related filters or AST view shown as unavailable, with explanation |

### 10.3 Error
| Situation | Behavior |
|---|---|
| Invalid or non-public repo URL | Inline validation with the specific reason |
| Repo exceeds size cap | Message with limit and actual size |
| GitHub rate limit | Message with retry time. Job pauses and auto-retries where possible. |
| Partial parse failures (incl. macro-heavy C++) | Indexing completes. Affected files fall back to text chunking, listed in a non-blocking warning. |
| Indexing job fails | "Failed" with reason and "Retry". Never shown as Ready. |
| LLM or embedding error/timeout | Chat banner with "Try again". Conversation preserved. |
| Any usage limit reached | Names the limit and reset time (FR-11.3) |
| Session expired | Prompt to sign in, return to same page |
| Another user's repo | Generic "not found" (do not reveal existence) |
| Citation failed validation | Dropped silently. If a claim is left unsupported, flag the answer "partially unsupported". |

---

## 11. MVP Scope

### 11.1 In Scope
- GitHub OAuth sign-in
- Public repo ingestion: code, Markdown docs, capped commits, capped issues/PRs
- AST-aware chunking for **Python and C++** with fallback chunker
- Hybrid retrieval with source-type filtering
- Cited, streamed Q&A with short thread memory
- Onboarding guide generation, in-app view, Markdown download
- Incremental re-index
- Repo list, delete, status, indexing progress
- Chunk inspector
- Feedback ratings
- Usage limits with visible quota
- Evaluation harness with naive baseline and prompt-injection test
- One pre-indexed sample repo
- README with architecture, rationale, evaluation results, known limitations

### 11.2 Out of Scope (do not build)
- Private repos and GitHub App installation
- Teams, sharing, organizations, billing, tiers, bring-your-own-key
- AST support for languages beyond Python and C++
- Full commit diffs, PR review comments, issue comments
- Code generation, editing, or PR creation by the assistant
- IDE/browser extensions, Slack/chat integrations
- Webhook-based auto re-indexing
- Cross-repo questions
- Call-graph or dependency-graph analysis
- Macro expansion or full C++ preprocessing
- Fine-tuning
- Admin dashboard, analytics suite
- Cross-session user memory
- Multi-language UI

### 11.3 Success Criteria

**Product**
1. Sign-in to first cited answer on a mid-size repo in **under 20 minutes** (including indexing).
2. Guide generation succeeds on **≥ 3 distinct real repos** (at least one Python, one C++), every section cited.
3. Chunk inspector clearly shows AST-aware splits for Python and C++, plus a visible fallback case.

**Quality (via F10)**
4. Eval set of **≥ 30 questions across ≥ 2 repos** (one Python, one C++). Correct source in retrieved context ≥ **80%**.
5. **AST-aware chunking beats the naive fixed-size baseline** on the same set, documented per language. This is the key technical-depth proof.
6. Citation validity ≥ **95%**.
7. Spot-check of 20 answers: ≥ 80% rated correct and helpful by the owner.
8. Prompt-injection test passes.

**Reliability**
9. No indexing failure leaves a repo in a false "Ready" state.
10. Incremental re-index yields an index equivalent to a fresh full index on the same SHA (verified on ≥ 1 repo).

**Portfolio**
11. README with architecture, design decisions, evaluation table, known limitations.
12. Deployed demo link and a short recorded walkthrough.
13. Setup works via one documented flow (compose file).

---

## 12. Risks and Open Questions

| # | Risk / Question | Mitigation |
|---|---|---|
| R1 | LLM hallucinates beyond retrieved context | Context-only prompting, citation validation (FR-5.7), "insufficient evidence" behavior |
| R2 | GitHub rate limits slow ingestion | OAuth token, caps (A2, D7), backoff |
| R3 | Embedding and LLM cost during demos | Usage limits (D11), small sample repo |
| R4 | AST parse edge cases (malformed or generated code) | Fallback chunker, logged and surfaced (FR-3.5) |
| R5 | Prompt injection via repo content | FR-5.8, NFR-11, injection test (FR-10.3) |
| R6 | Scope creep toward a general "chat with docs" tool | Enforce the out-of-scope list |
| R7 | C++ parsing complexity delays the MVP | Python first, C++ second **[A11]**. Fallback chunker covers C++ if it slips. |
| R8 | Provider free-tier limits or model changes affect cost and eval reproducibility | Interfaces (NFR-17), record model names (FR-10.5), embedding model fixed per index (FR-4.6) |
| Q1 | Which sample and eval repos? | **Owner chooses.** Proposal: one moderate Python repo and one moderate C++ repo with active issues. |

---

## 13. Assumptions Register

| ID | Assumption |
|---|---|
| A1 | Portfolio-grade product for resume and interviews, not a commercial SaaS |
| A2 | Commits capped at 500, issues/PRs at 300, no comments |
| A4 | Hybrid retrieval is needed because developers query by exact identifiers |
| A5 | Retain the latest 3 guide versions per repo |
| A6 | Prompt-injection protection is awareness-level (data/instruction separation, read-only behavior), verified by a planted-instruction test, not a full security program |
| A7 | No admin console |
| A8 | Two roles only: anonymous and signed-in owner |
| A9 | No full repo clone retained after indexing |
| A10 | An OAuth token is used for GitHub API calls to get workable rate limits |
| A11 | **Build order within AST chunking: Python first, complete the pipeline and evaluation on it, then add C++.** Python-only is an acceptable fallback if C++ slips. |
| A12 | One parsing library (tree-sitter proposed) covers both languages, with a per-language module behind one interface |

---

## 14. Agent Working Rules

- Build only what is listed under **MVP In Scope**. If something seems missing, **ask**.
- Keep it simple: one database, one background-job mechanism, no microservices.
- Every feature maps to a requirement ID. Reference IDs in commit messages and tests.
- **Build order:** F2 → F3 (Python) → F4 → **F10 (eval harness with baseline)** → F5 → F3 (C++) → F6 → F7 → F8/F9/F11 → F10 additions (injection test, C++ eval). Build F1 and screens as needed to support each step.
- Run the evaluation harness after any change to chunking or retrieval and record the numbers.
- When choosing providers (D5), apply the stated criteria, then record the choice and exact model names in the README.
