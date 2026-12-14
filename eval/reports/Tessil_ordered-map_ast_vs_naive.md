# Evaluation Report: Tessil/ordered-map

- **Generated at:** `2026-12-14T02:35:31.441210Z`
- **Commit SHA:** `88b7a58f5e9be7f87998bbcbdd3865023738ef92`
- **Embedding model:** `gemini-embedding-001` (`dim=768`)
- **Chunk max tokens:** `512`
- **Retrieval:** `top_k_vector=20`, `top_k_keyword=20`, `top_k_symbol=20`, `budget=6000`, `rrf_k=60`

## AST vs. Naive Baseline

| Metric | AST-aware | Naive baseline | Delta |
|---|---|---|---|
| File hit-rate | 100.0% | 100.0% | +0.0% |
| Symbol hit-rate | 93.3% | 0.0% | +93.3% |
| Any hit-rate | 100.0% | 100.0% | +0.0% |

## Per-Question Breakdown

| ID | AST file | AST symbol | Naive file | Naive symbol |
|---|---|---|---|---|
| q01 | PASS | PASS | PASS | MISS |
| q02 | PASS | PASS | PASS | MISS |
| q03 | PASS | PASS | PASS | MISS |
| q04 | PASS | PASS | PASS | MISS |
| q05 | PASS | MISS | PASS | MISS |
| q06 | PASS | PASS | PASS | MISS |
| q07 | PASS | PASS | PASS | MISS |
| q08 | PASS | PASS | PASS | MISS |
| q09 | PASS | PASS | PASS | MISS |
| q10 | PASS | PASS | PASS | MISS |
| q11 | PASS | PASS | PASS | MISS |
| q12 | PASS | PASS | PASS | MISS |
| q13 | PASS | PASS | PASS | MISS |
| q14 | PASS | PASS | PASS | MISS |
| q15 | PASS | PASS | PASS | MISS |
