# Evaluation Report: pallets/itsdangerous

- **Generated at:** `2026-12-12T05:56:01.432714Z`
- **Commit SHA:** `672971d66a2ef9f85151e53283113f33d642dabd`
- **Embedding model:** `gemini-embedding-001` (`dim=768`)
- **Chunk max tokens:** `512`
- **Retrieval:** `top_k_vector=20`, `top_k_keyword=20`, `top_k_symbol=20`, `budget=6000`, `rrf_k=60`

## AST vs. Naive Baseline

| Metric | AST-aware | Naive baseline | Delta |
|---|---|---|---|
| File hit-rate | 100.0% | 100.0% | +0.0% |
| Symbol hit-rate | 100.0% | 100.0% | +0.0% |
| Any hit-rate | 100.0% | 100.0% | +0.0% |

## Per-Question Breakdown

| ID | AST file | AST symbol | Naive file | Naive symbol |
|---|---|---|---|---|
| q01 | PASS | PASS | PASS | PASS |
| q02 | PASS | PASS | PASS | PASS |
| q03 | PASS | PASS | PASS | PASS |
| q04 | PASS | PASS | PASS | PASS |
| q05 | PASS | PASS | PASS | PASS |
| q06 | PASS | PASS | PASS | PASS |
| q07 | PASS | PASS | PASS | PASS |
| q08 | PASS | PASS | PASS | PASS |
| q09 | PASS | PASS | PASS | PASS |
| q10 | PASS | PASS | PASS | PASS |
| q11 | PASS | PASS | PASS | PASS |
| q12 | PASS | PASS | PASS | PASS |
| q13 | PASS | PASS | PASS | PASS |
| q14 | PASS | PASS | PASS | PASS |
| q15 | PASS | PASS | PASS | PASS |
