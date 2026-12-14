# Evaluation Report: pallets/itsdangerous

- **Generated at:** `2026-12-14T10:52:11.569479Z`
- **Commit SHA:** `672971d66a2ef9f85151e53283113f33d642dabd`
- **Embedding model:** `gemini-embedding-001` (`dim=768`)
- **Chunk max tokens:** `512`
- **Retrieval:** `top_k_vector=20`, `top_k_keyword=20`, `top_k_symbol=20`, `budget=6000`, `rrf_k=60`

## AST vs. Naive Baseline

| Metric | AST-aware | Naive baseline | Delta |
|---|---|---|---|
| File hit-rate | 15/15 (100.0%) | 15/15 (100.0%) | +0.0% |
| Symbol hit-rate | 15/15 (100.0%) | 15/15 (100.0%) | +0.0% |
| Line-span overlap hit-rate | 15/15 (100.0%) | 15/15 (100.0%) | +0.0% |
| Full-symbol intact in 1 chunk | 15/15 (100.0%) | 15/15 (100.0%) | +0.0% |
| Mean target line coverage | 100.0% | 81.3% | +18.7% |

## Context Budget Sweep

| Budget (tokens) | AST span overlap | Naive span overlap | AST intact (1 chunk) | Naive intact (1 chunk) | AST mean line cov | Naive mean line cov |
|---|---|---|---|---|---|---|
| 1000 | 14/15 (93.3%) | 10/15 (66.7%) | 13/15 (86.7%) | 9/15 (60.0%) | 84.6% | 59.7% |
| 2000 | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 13/15 (86.7%) | 94.8% | 78.5% |
| 4000 | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 100.0% | 81.3% |
| 6000 | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 100.0% | 81.3% |

## Per-Question Breakdown

| ID | AST file | Naive file | AST span | Naive span | AST intact | Naive intact |
|---|---|---|---|---|---|---|
| q01 | PASS | PASS | PASS | PASS | PASS | PASS |
| q02 | PASS | PASS | PASS | PASS | PASS | PASS |
| q03 | PASS | PASS | PASS | PASS | PASS | PASS |
| q04 | PASS | PASS | PASS | PASS | PASS | PASS |
| q05 | PASS | PASS | PASS | PASS | PASS | PASS |
| q06 | PASS | PASS | PASS | PASS | PASS | PASS |
| q07 | PASS | PASS | PASS | PASS | PASS | PASS |
| q08 | PASS | PASS | PASS | PASS | PASS | PASS |
| q09 | PASS | PASS | PASS | PASS | PASS | PASS |
| q10 | PASS | PASS | PASS | PASS | PASS | PASS |
| q11 | PASS | PASS | PASS | PASS | PASS | PASS |
| q12 | PASS | PASS | PASS | PASS | PASS | PASS |
| q13 | PASS | PASS | PASS | PASS | PASS | PASS |
| q14 | PASS | PASS | PASS | PASS | PASS | PASS |
| q15 | PASS | PASS | PASS | PASS | PASS | PASS |
