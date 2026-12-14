# Evaluation Report: Tessil/ordered-map

- **Generated at:** `2026-12-14T10:57:35.323441Z`
- **Commit SHA:** `88b7a58f5e9be7f87998bbcbdd3865023738ef92`
- **Embedding model:** `gemini-embedding-001` (`dim=768`)
- **Chunk max tokens:** `512`
- **Retrieval:** `top_k_vector=20`, `top_k_keyword=20`, `top_k_symbol=20`, `budget=6000`, `rrf_k=60`

## AST vs. Naive Baseline

| Metric | AST-aware | Naive baseline | Delta |
|---|---|---|---|
| File hit-rate | 15/15 (100.0%) | 15/15 (100.0%) | +0.0% |
| Symbol hit-rate | 15/15 (100.0%) | 14/15 (93.3%) | +6.7% |
| Line-span overlap hit-rate | 15/15 (100.0%) | 11/15 (73.3%) | +26.7% |
| Full-symbol intact in 1 chunk | 7/15 (46.7%) | 6/15 (40.0%) | +6.7% |
| Mean target line coverage | 81.8% | 58.8% | +23.0% |

## Context Budget Sweep

| Budget (tokens) | AST span overlap | Naive span overlap | AST intact (1 chunk) | Naive intact (1 chunk) | AST mean line cov | Naive mean line cov |
|---|---|---|---|---|---|---|
| 1000 | 15/15 (100.0%) | 2/15 (13.3%) | 7/15 (46.7%) | 0/15 (0.0%) | 79.1% | 9.4% |
| 2000 | 15/15 (100.0%) | 6/15 (40.0%) | 7/15 (46.7%) | 3/15 (20.0%) | 80.8% | 31.3% |
| 4000 | 15/15 (100.0%) | 10/15 (66.7%) | 7/15 (46.7%) | 5/15 (33.3%) | 81.5% | 52.2% |
| 6000 | 15/15 (100.0%) | 11/15 (73.3%) | 7/15 (46.7%) | 6/15 (40.0%) | 81.8% | 58.8% |

## Per-Question Breakdown

| ID | AST file | Naive file | AST span | Naive span | AST intact | Naive intact |
|---|---|---|---|---|---|---|
| q01 | PASS | PASS | PASS | PASS | MISS | MISS |
| q02 | PASS | PASS | PASS | PASS | PASS | MISS |
| q03 | PASS | PASS | PASS | PASS | PASS | PASS |
| q04 | PASS | PASS | PASS | MISS | PASS | MISS |
| q05 | PASS | PASS | PASS | MISS | PASS | MISS |
| q06 | PASS | PASS | PASS | PASS | PASS | PASS |
| q07 | PASS | PASS | PASS | PASS | MISS | MISS |
| q08 | PASS | PASS | PASS | PASS | PASS | PASS |
| q09 | PASS | PASS | PASS | PASS | PASS | PASS |
| q10 | PASS | PASS | PASS | PASS | MISS | MISS |
| q11 | PASS | PASS | PASS | MISS | MISS | MISS |
| q12 | PASS | PASS | PASS | PASS | MISS | PASS |
| q13 | PASS | PASS | PASS | PASS | MISS | MISS |
| q14 | PASS | PASS | PASS | MISS | MISS | MISS |
| q15 | PASS | PASS | PASS | PASS | MISS | PASS |
