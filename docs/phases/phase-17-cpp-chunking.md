# Phase 17: C++ AST Chunking & Header/Implementation Linking

**Mode:** `YOU` (core C++ chunker) + `PAIR` (registry, linking, eval set) per [LEARNING_PATH.md](../LEARNING_PATH.md) §2  
**Scope:** Phase 17 from [IMPLEMENTATION_PLAN.md](../IMPLEMENTATION_PLAN.md) (`FR-3.10–FR-3.14`, `A11`, `A12`, [ARCHITECTURE.md](../ARCHITECTURE.md) §11.1–§11.2).

---

## 1. Concept Brief

- **Namespaces & templates as context (`FR-3.10`, `FR-3.11`):** Creating a chunk for every `namespace { ... }` block would wrap half a file in one huge chunk. Instead, `chunk_cpp()` walks inside `namespace_definition` (and `#ifdef` header guard `preproc_ifdef` containers), pushes enclosing scopes onto `scope_stack`, unwraps `template_declaration` wrappers while keeping `template <...>` in the chunk text, and records canonical `parent_symbol` + `qualified_symbol_name` (`app::auth::Verifier::verify`).
- **Canonical qualified names (`FR-3.12`):** Out-of-line C++ definitions often spell template arguments (`app::auth::Box<T>::operator==`), whereas header declarations sit inside `class Box`. Stripping template parameter/argument lists (`<T>`, while sparing `operator<` / `operator<<` / `operator<=>`) gives both header declarations and `.cpp` implementations identical `qualified_symbol_name` and `parent_symbol` metadata.
- **Unparseable macro regions (`FR-3.13`, `FR-3.5`):** Because C++ macros are not expanded (`NFR-8`), custom inline/export/DSL macros can produce localized tree-sitter `ERROR` regions. Rather than discarding clean sibling AST functions in the same file, `chunk_cpp()` falls back regionally on `ERROR` nodes (emitting `chunking_method="fallback"` + `ChunkWarning`), and raises `ChunkParseError` for full-file fallback when no valid AST symbols can be recovered.
- **Retrieval expansion (`FR-3.12`):** When top fused retrieval hits include `language="cpp"` chunks, `retrieve_context()` queries `get_linked_cpp_chunks()` to pull sibling declarations/implementations across other files (matching `qualified_symbol_name`, member → class `parent_symbol`, and class → member links) without adding extra DB queries for Python repos.

---

## 2. What Was Built

1. **Dependencies & Configurable Extensions (`FR-3.14`):**
   - Added `tree-sitter-cpp>=0.23.0,<1.0.0` to [`pyproject.toml`](../../backend/pyproject.toml).
   - Updated [`registry.py`](../../backend/app/chunking/registry.py), [`pipeline.py`](../../backend/app/services/ingestion/pipeline.py), [`eval_runner.py`](../../backend/app/services/retrieval/eval_runner.py), and [`cli/__main__.py`](../../backend/app/cli/__main__.py) to pass `Settings.cpp_extension_tuple` (default `.h,.hpp,.cpp,.cc,.cxx`) without changing Python chunking.
2. **Pure C++ AST Chunker:**
   - Created [`cpp.py`](../../backend/app/chunking/cpp.py) supporting classes, structs, enums, free functions, member functions, header function prototypes, oversized inner splitting, regional + full-file macro/syntax fallbacks, and configurable C++ extensions.
3. **Header ↔ Implementation Linking:**
   - Added `get_linked_cpp_chunks()` in [`repositories/chunks.py`](../../backend/app/repositories/chunks.py) and retrieval expansion in [`services/retrieval/service.py`](../../backend/app/services/retrieval/service.py).
4. **Tests & C++ Eval Question Set:**
   - Added unit/golden tests in [`test_cpp_chunker.py`](../../backend/tests/unit/test_cpp_chunker.py) and integration tests in [`test_cpp_linking_retrieval.py`](../../backend/tests/integration/test_cpp_linking_retrieval.py).
   - Added 15 verified C++ questions for `Tessil/ordered-map` in [`tessil_ordered_map.json`](../../eval/questions/tessil_ordered_map.json) and loader test in [`test_eval_runner.py`](../../backend/tests/integration/test_eval_runner.py).

---

## 3. Commands to Run

```powershell
python -m pytest backend/tests/unit/test_cpp_chunker.py backend/tests/unit/test_python_chunker.py backend/tests/integration/test_cpp_linking_retrieval.py -v
python -m pytest backend/tests -v
```
