# Phase 7: Hybrid Retrieval (Lean)

**Mode:** `PAIR` (Postgres vector/keyword/trigram queries, context assembly, retrieval orchestrator) + `YOU` (reciprocal-rank fusion and intent rules)  
**Scope:** Lean Phase 7 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`FR-4.2`–`FR-4.5`, `ARCHITECTURE.md` §11.2, `DATABASE.md` §6.2–§6.3).

---

## 1. Concept Brief

- **Why combine vector + keyword + symbol search:** Vector cosine similarity captures natural-language meaning ("how does auth work?"), while Postgres full-text search (`tsvector` + `ts_rank_cd`) and trigram matching (`pg_trgm`) catch exact identifiers, filenames, and snake/camel-case symbols.
- **Reciprocal-Rank Fusion (RRF):** Vector distances, `ts_rank_cd` scores, and trigram similarities have completely different scales. RRF merges lists using only rank positions—`score += list_weight * source_weight / (k + rank)`—so a chunk appearing near the top of multiple channels rises naturally without fragile score normalization.
- **Intent biasing & token budget:** Simple rule-based intent (`HISTORY` vs `STRUCTURE` vs `GENERAL`) tilts weights toward commits/issues or code/docs, and context assembly deduplicates overlapping file lines within `RETR_CONTEXT_TOKEN_BUDGET`.

---

## 2. What Was Built (`PAIR` Mode)

1. **[repositories/chunks.py](../../backend/app/repositories/chunks.py):**
   - `_published_chunk_filters()`: enforces `repo_id` + `state="published"` (staged chunks are never returned) plus optional `source_types` and `path_prefix` filters.
   - `search_chunks_vector()`: exact cosine distance sort over `Chunk.embedding`.
   - `search_chunks_keyword()`: OR `to_tsquery('simple', ...)` against `chunks_fts` (`search_vector`) ranked by `ts_rank_cd`.
   - `search_chunks_symbol()`: exact identifier/path boost + `pg_trgm` `similarity()` on `qualified_symbol_name` and `file_path`.
2. **[services/retrieval/assembler.py](../../backend/app/services/retrieval/assembler.py):** `assemble_context()` deduplicates overlapping line ranges and duplicate IDs, packs within `token_budget`, assigns handles `[1]`, `[2]`, ..., and produces `RetrievalTrace` (IDs + scores only).
3. **[services/retrieval/service.py](../../backend/app/services/retrieval/service.py):** `retrieve_context()` orchestrates query embedding → 3 Postgres searches → `classify_query_intent` → `reciprocal_rank_fusion` → `assemble_context`.
4. **Stubs for your `YOU`-mode tasks:** [`intent.py`](../../backend/app/services/retrieval/intent.py) and [`fusion.py`](../../backend/app/services/retrieval/fusion.py).
5. **Tests:** [`unit/test_retrieval_assembler.py`](../../backend/tests/unit/test_retrieval_assembler.py) and [`integration/test_retrieval_postgres.py`](../../backend/tests/integration/test_retrieval_postgres.py).

---

## 3. Your Turn (`YOU` Mode): Implement `intent.py` & `fusion.py`

### A. [`backend/app/services/retrieval/intent.py`](../../backend/app/services/retrieval/intent.py)
1. **`classify_query_intent(query: str) -> QueryIntent`** (`FR-4.5`, no LLM call):
   - Lowercase `query` and check keyword/phrase rules:
     - History cues (`"why"`, `"when"`, `"who"`, `"changed"`, `"history"`, `"commit"`, `"issue"`, `"pr"`, `"introduced"`, `"regression"`, `"fixed"`) → return `QueryIntent.HISTORY`.
     - Structure cues (`"how does"`, `"how do"`, `"where is"`, `"where are"`, `"class"`, `"function"`, `"method"`, `"implement"`, `"work"`, `"module"`) → return `QueryIntent.STRUCTURE`.
     - Otherwise → return `QueryIntent.GENERAL`.
2. **`source_type_weights(intent: QueryIntent) -> dict[str, float]`**:
   - `HISTORY`: boost `"commit"`, `"issue"`, `"pr"` (e.g. `1.4`) and keep `"code"`, `"doc"` at `1.0`.
   - `STRUCTURE`: boost `"code"` (`1.3`), `"doc"` (`1.2`), and keep `"commit"`, `"issue"`, `"pr"` at `0.8`.
   - `GENERAL`: `1.0` for all source types.

### B. [`backend/app/services/retrieval/fusion.py`](../../backend/app/services/retrieval/fusion.py)
Implement `reciprocal_rank_fusion(ranked_channels, *, k=60, channel_weights=None, source_weights=None) -> list[FusedChunk]`:
1. Validate `k > 0`.
2. Keep two dicts keyed by `chunk.id`:
   - `scores: dict[UUID, float]` (initialized `0.0`)
   - `chunks_by_id: dict[UUID, Chunk]`
   - `ranks_by_id: dict[UUID, dict[str, int]]`
3. For each `(channel_name, candidates)` in `ranked_channels.items()`:
   - `ch_weight = channel_weights.get(channel_name, 1.0)` if `channel_weights` else `1.0`.
   - For `rank, candidate` in `enumerate(candidates, start=1)`:
     - `src_weight = source_weights.get(candidate.chunk.source_type, 1.0)` if `source_weights` else `1.0`.
     - Add `(ch_weight * src_weight) / (k + rank)` to `scores[candidate.chunk.id]`.
     - Record `ranks_by_id[candidate.chunk.id][channel_name] = rank`.
4. Sort by `(-score, str(chunk_id))` and return `[FusedChunk(chunk=..., score=..., channel_ranks=...) ...]`.

### C. Also add unit tests in `backend/tests/unit/test_intent_and_fusion.py`
Test:
- `classify_query_intent` returns `HISTORY`, `STRUCTURE`, and `GENERAL` for representative queries.
- `reciprocal_rank_fusion` ranks a chunk appearing in multiple channels above a chunk appearing in only one, applies `source_weights` cleanly, and stays deterministic.

---

## 4. Commands to Run

1. **Run unit tests for assembler & your intent/fusion tests:**
   ```powershell
   python -m pytest backend/tests/unit/test_retrieval_assembler.py backend/tests/unit/test_intent_and_fusion.py -v
   ```
2. **Run Postgres retrieval integration tests:**
   ```powershell
   python -m pytest backend/tests/integration/test_retrieval_postgres.py -v
   ```
3. **Run full suite:**
   ```powershell
   python -m pytest backend/tests -v
   ```

---

## 5. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words before starting Phase 8:
1. Why combine vector and keyword search for code?
2. How does fusion work without comparing scores?
