# LEARNING PATH

Companion to IMPLEMENTATION_PLAN.md and AGENTS.md §1A (Learning Mode). Goal: **you** build this project, understand every part, and can defend it in an interview.

---

## 1. 2-Day Scope (current iteration)

### Honest scoping
The full plan (26 phases) is weeks of work, even for an experienced developer. In 2 days, while learning, the right target is the part that makes the strongest interview story:

> **AST-aware chunking → hybrid retrieval → evaluation showing it beats fixed-size chunking** (milestone **M2**), plus a cited answer from the command line if time allows (Phase 9).

**Explicitly out of the 2 days:** sign-in/auth, HTTP API, frontend, quotas, guides, C++, re-indexing, inspector, deployment, and commit/issue ingestion. They remain in the plan for later. **Do not list them on your resume until built.** Claim only what you can demo and measure.

### Lean variants (these override IMPLEMENTATION_PLAN.md for now)
| Phase | Lean version for the 2 days |
|---|---|
| 1 Scaffold | Folders per ARCHITECTURE §6, config validation, error envelope, health endpoint, compose with Postgres+pgvector. Skip CI polish. |
| 2 Schema | Only `users`, `repositories`, `jobs`, `chunks` (all constraints and indexes from DATABASE.md). Other tables are added by later migrations. |
| 3 Providers/jobs | Interfaces plus fakes. Jobs: status and stage updates only. **Skip** lease, heartbeat, backoff for now. |
| 4 GitHub | Metadata, head SHA, archive download with safe extraction, file filter, size caps. **Skip** commits, issues, PRs. |
| 5 Chunking | Python chunker, Markdown chunker, fallback chunker, naive baseline. **Skip** commit/issue chunkers. |
| 6 Pipeline | Chunk → embed (batched, reuse by hash) → atomic publish. CLI command to index a repo. |
| 7 Retrieval | Vector + keyword + symbol search, fusion, filters, context assembly. |
| 8 Eval | 15 questions on one Python repo, AST vs naive hit-rate report. **M2.** |
| 9 Answering | *Stretch:* CLI answer with citations and validation. |

### Schedule (assumes ~9 focused hours per day; adjust, order matters more than hours)
**Before Day 1 (about 1.5 h): environment**
- Windows: enable virtualization, install WSL2 and Docker Desktop. Check that a test container runs. **If Docker is not working after about 45 minutes**, switch to a managed Postgres that supports pgvector and set `DATABASE_URL`. Do not lose a day to this.
- Install Python 3.12 and Git. Create the GitHub repo and put the five docs plus `AGENTS.md`, `DECISIONS.md`, `LEARNING_PATH.md` in it (docs in `docs/`, `AGENTS.md` at the root).
- Create a Gemini API key in Google AI Studio and a read-only GitHub token for development. Keep both in your local `.env` only.
- Clone `psf/requests` locally and skim it (you will write eval questions about it).

**Day 1: foundations to chunks (≈ 9.5 h)**
| Time | Task | Mode |
|---|---|---|
| 0.5 h | Doc-only edits listed in DECISIONS.md (a gentle first agent task) | DRAFT |
| 1 h | Phase 1 lean scaffold | DRAFT |
| 1.5 h | Phase 2 lean schema. You then write 3 constraint tests yourself. | DRAFT + YOU |
| 0.5 h | Phase 3 interfaces and fakes | PAIR |
| 1.5 h | Phase 4 lean GitHub fetch + safe extraction | PAIR |
| 4.5 h | **Phase 5 chunking:** you write the Python chunker and its golden tests. Markdown, fallback, naive are paired. | YOU / PAIR |

**Day 2: pipeline to proof (≈ 9 h)**
| Time | Task | Mode |
|---|---|---|
| 2.5 h | Phase 6 pipeline, **you write the publish transaction** | YOU / PAIR |
| 2.5 h | **Phase 7 retrieval:** you write fusion and intent rules | YOU |
| 2 h | **Phase 8 eval:** you write the questions and metric, run AST vs naive | YOU |
| 2 h | Phase 9 answering (stretch), you write citation validation | YOU / PAIR |

**If you fall behind:** drop Phase 9 first, then simplify Phase 7 to vector + keyword (skip symbol search). **Never skip Phase 8**: the measured result is the point.

### After the 2 days (your pace)
Phases 10–16 give you the web app (this is where you learn React), then C++, guides, re-index, inspector, hardening, deployment.

---

## 2. Task Modes

| Mode | Who writes the code | Agent's role |
|---|---|---|
| **YOU** | You | Explains concepts, reviews your code, gives hints (not solutions). Full solution only if you ask after trying. |
| **PAIR** | You and the agent, step by step | Proposes a short plan and waits for your OK, then implements one small step at a time with explanations. |
| **DRAFT** | Agent | Writes it, explains it in plain language, and you must be able to run and explain it afterward. |

| Phase | Mode |
|---|---|
| 1 Scaffold, 2 Migrations, 21 Sample seeding, 24 Deployment | DRAFT |
| 3 Providers/jobs, 4 GitHub, 11 Limits, 12–13 API, 18 Guides, 19 Re-index, 20 Inspector, 23 Hardening | PAIR |
| 5 Python/C++ chunkers, 6 publish transaction, 7 Retrieval, 8 Eval, 9 citation validation, 10 authorization pattern, 17 C++ core, 22 Eval completion, 25 README | YOU |
| 14–16 Frontend | PAIR (you learn the React concepts, agent drafts styling) |

---

## 3. Concepts and Explain-Back Questions

After each task the agent asks you these (or similar). You answer **in your own words**. The task is not done until you can.

**Phase 1: Scaffold.** *Concepts:* layered architecture, config validation at startup, error envelope. *Explain back:* Why does the app refuse to start with a bad config? Why is there one place that maps errors to HTTP?

**Phase 2: Schema.** *Concepts:* primary/foreign keys, CHECK constraints, partial unique indexes, cascade deletes, why chunks have staged vs published state. *Explain back:* How does the database stop two active jobs on one repo? Why store `content_hash` on chunks?

**Phase 3: Providers and jobs.** *Concepts:* interfaces and fakes, dependency inversion, transient vs permanent errors. *Explain back:* Why do tests use fake providers? What makes an error retryable?

**Phase 4: GitHub ingestion.** *Concepts:* archive download at a fixed SHA, path traversal, rate limits and conditional requests, SSRF. *Explain back:* Why never fetch the user's URL directly? What can a malicious archive do?

**Phase 5: Chunking.** *Concepts:* syntax trees and tree-sitter, logical units vs arbitrary windows, oversize splitting, merging small units, why fallback must be recorded. *Explain back:* Why is splitting mid-function harmful for retrieval? How do you decide a chunk's context header? What happens when parsing fails?

**Phase 6: Pipeline.** *Concepts:* embeddings and vector dimension, batching, idempotent retries, atomic publish. *Explain back:* What goes wrong if chunks become visible before embedding finishes? Why delete superseded chunks before flipping staged ones?

**Phase 7: Retrieval.** *Concepts:* cosine similarity, full-text search, trigram matching, reciprocal-rank fusion, token budgets. *Explain back:* Why combine vector and keyword search for code? How does fusion work without comparing scores?

**Phase 8: Evaluation.** *Concepts:* hit-rate, baselines, controlled comparison, reproducibility. *Explain back:* What makes the AST-vs-naive comparison fair? What would invalidate your result?

**Phase 9: Answering.** *Concepts:* grounding, citation handles, validating model output, prompt injection, streaming. *Explain back:* Why drop citations that were not supplied? Why can't a planted README instruction do real damage here?

**Phase 10: Auth.** *Concepts:* OAuth flow, `state`, sessions, hashed tokens, CSRF, authorization at the data layer, 404 vs 403. *Explain back:* Why store only a hash of the session token? Why does a non-owner get "not found"?

**Phase 11: Limits.** *Concepts:* atomic counters, race conditions, refunds. *Explain back:* How do concurrent requests avoid exceeding a quota?

**Phases 12–13: API.** *Concepts:* REST conventions, request pipeline order, SSE streaming, error codes. *Explain back:* Why validate before authorization checks? What happens when a stream fails midway?

**Phases 14–16: Frontend.** *Concepts:* React components and state, server state with a query library, TypeScript types generated from the API, safe Markdown rendering. *Explain back:* Why must model output never render raw HTML or remote images? Why generate types instead of writing them?

**Phase 17: C++.** *Concepts:* templates, namespaces, declaration vs definition. *Explain back:* Why link header and implementation chunks by qualified name?

**Phase 18–19: Guides, re-index.** *Concepts:* multi-step generation with resume, incremental indexing via content hashes. *Explain back:* How do you prove incremental equals a full index?

**Phases 22–25: Quality, hardening, deploy.** *Concepts:* measured tuning, failure drills, backups and restore tests. *Explain back:* What is your recovery plan if the server dies tonight?

---

## 4. Interview Stories to Be Able to Tell

1. **Why AST-aware chunking** and the measured difference from fixed-size chunks (your Phase 8 numbers).
2. **Why hybrid retrieval** for code: identifiers need exact matching, intent needs semantics.
3. **Atomic publish:** how a failed index never leaves a half-built repo marked ready.
4. **Trust boundaries:** repo content is untrusted data, so the model has no tools, output is sanitized, and citations are validated.

Practice each in 90 seconds, out loud, using your own code and numbers.
