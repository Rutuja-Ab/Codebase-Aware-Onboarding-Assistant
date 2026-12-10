# Phase 5: Chunking Framework & Python AST Chunking (Lean)

**Mode:** `PAIR` (base contract, fallback, Markdown, naive baseline, registry) + `YOU` (Python AST chunker + golden tests)  
**Scope:** Lean Phase 5 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`FR-3.1`–`FR-3.9`, `FR-10.2`). Skip commit/issue chunkers for now.

---

## 1. Concept Brief

- **AST-aware vs. arbitrary windows:** Fixed-size text windows cut functions and classes in half, separating signatures/docstrings from logic. Parsing Python into a syntax tree with `tree-sitter` emits one chunk per logical unit (`function`, `class`, `method`, module constant/config block).
- **Oversize splitting & small-unit merging:** Units larger than `max_tokens` split at inner syntactic boundaries (e.g., methods of a class, or statement blocks inside a function)—never mid-statement (`FR-3.3`). Tiny adjacent units (e.g., imports or short constants) can merge together within `max_tokens` (`FR-3.4`).
- **Context headers & recorded fallback:** Every chunk carries a context header (file path + enclosing class/scope) so retrieval knows where a symbol belongs. If `tree-sitter` reports a syntax error, `registry.py` falls back to line-aware chunking and records a `ChunkWarning` (`FR-3.5`).

---

## 2. What Was Built (`PAIR` Mode)

1. **Dependencies ([`backend/pyproject.toml`](../../backend/pyproject.toml)):** Added `tree-sitter` (`0.27.0`) and `tree-sitter-python` (`0.25.0`).
2. **Pure contracts & helpers ([`chunking/base.py`](../../backend/app/chunking/base.py)):** `ChunkRecord`, `ChunkWarning`, `ChunkResult`, `ChunkParseError`, `Chunker` protocol, `estimate_tokens()`, `compute_content_hash()`, and `make_chunk_record()`. Zero imports from `db/`, `models/`, `providers/`, or `api/`.
3. **Line-aware fallback ([`chunking/fallback.py`](../../backend/app/chunking/fallback.py)):** `chunk_lines_with_overlap()` splits along line boundaries with overlap and `# file: <path>` header.
4. **Markdown heading chunker ([`chunking/markdown.py`](../../backend/app/chunking/markdown.py)):** `chunk_markdown()` splits by ATX headings while ignoring `#` inside fenced code blocks, preserving heading hierarchy (`Project > Setup > Env`).
5. **Naive baseline ([`chunking/naive.py`](../../backend/app/chunking/naive.py)):** `chunk_naive_fixed()` produces fixed-size character windows with `chunking_method="naive"` for the Phase 8 evaluation comparison (`FR-10.2`).
6. **Registry & fallback warning ([`chunking/registry.py`](../../backend/app/chunking/registry.py)):** `chunk_file()` dispatches by `strategy` (`ast` vs `naive`) and extension, catching `ChunkParseError` to fall back and attach a `ChunkWarning`.
7. **Stub for your task ([`chunking/python.py`](../../backend/app/chunking/python.py)):** Typed `chunk_python(...)` stub ready for your implementation.
8. **Basic & purity tests ([`unit/test_chunkers_basic.py`](../../backend/tests/unit/test_chunkers_basic.py)):** Covers purity (no `sqlalchemy`/`db`/`providers`/`api` imports), fallback, markdown, naive, and registry fallback-with-warning behavior.

---

## 3. Your Turn (`YOU` Mode): Implement `python.py` & Golden Tests

### A. Outline for [`backend/app/chunking/python.py`](../../backend/app/chunking/python.py)
Verified `tree-sitter` API on your machine:
```python
PY_LANGUAGE = tree_sitter.Language(tree_sitter_python.language())
parser = tree_sitter.Parser(PY_LANGUAGE)
tree = parser.parse(content.encode("utf-8"))
```
Step-by-step pseudocode for `chunk_python(*, file_path: str, content: str, max_tokens: int = 512) -> ChunkResult`:
1. **Empty & syntax-error guard:**
   - If `not content.strip()`, return `ChunkResult()`.
   - Parse `content.encode("utf-8")`. If `tree.root_node.has_error`, raise `ChunkParseError("Python syntax error")` so `registry.py` falls back and records a `ChunkWarning` (`FR-3.5`).
2. **Walk top-level children of `tree.root_node`:**
   - Handle `decorated_definition`: unwrap its inner `definition` child (`function_definition` or `class_definition`), while keeping the outer `decorated_definition`'s `start_byte`/`start_point` so decorators stay attached (`FR-3.9`)!
   - Handle `function_definition`: emit a `function` chunk (`symbol_name`, `qualified_symbol_name=name`, `symbol_kind="function"`). If its token count exceeds `max_tokens`, split its `block` body at inner statement boundaries (`FR-3.3`) while keeping the signature/header.
   - Handle `class_definition`:
     - If the whole class fits within `max_tokens`, emit one `class` chunk (`symbol_kind="class"`).
     - If it exceeds `max_tokens`, split by class `block` children: emit a class header/attributes summary (if any) and emit each `method` (`function_definition` / `decorated_definition` inside the class) with `parent_symbol=class_name`, `qualified_symbol_name=f"{class_name}.{method_name}"`, `symbol_kind="method"` (`FR-3.2`, `FR-3.3`).
   - Handle module-level statements (`import_statement`, `import_from_statement`, `expression_statement` / assignments / config blocks): buffer small adjacent module statements and merge them while `estimate_tokens(merged) <= max_tokens` (`FR-3.4`, `FR-3.9`), using `symbol_kind="module"` or `"constant"`.
3. **Context headers & `ChunkRecord` creation:**
   - Prefix each chunk's text with `# file: {file_path}\n` (or `# file: {file_path} | scope: {parent_symbol}\n` when inside a class).
   - Use `make_chunk_record(..., source_type="code", language="python", chunking_method="ast", start_line=node.start_point.row + 1, end_line=node.end_point.row + 1)` and sequential `chunk_index` (`0, 1, 2, ...`).
   - Remember: keep `python.py` pure (import only stdlib, `tree_sitter`, `tree_sitter_python`, and `app.chunking.base`)!

### B. Golden Tests (`backend/tests/unit/test_python_chunker.py` + `backend/tests/fixtures/`)
Write golden-file tests covering:
1. Module imports + decorated function with docstring + small class (`symbol_name`, `start_line`/`end_line`, context header).
2. Oversized class splitting into separate `method` chunks with `parent_symbol` and `qualified_symbol_name` (`ClassName.method_name`).
3. Small adjacent constants/imports merging cleanly within `max_tokens`.
4. Syntax-error `.py` file called via `chunk_file(...)` falling back to `chunking_method="fallback"` and emitting a `ChunkWarning`.

---

## 4. Commands to Run

1. **Run existing tests right now:**
   ```powershell
   $env:DATABASE_URL="postgresql://rag:rag_dev_password@localhost:5433/rag"
   python -m pytest backend/tests -v
   ```
   Expected: `61 passed`.
2. **Run your Python chunker tests after implementing `python.py`:**
   ```powershell
   python -m pytest backend/tests/unit/test_python_chunker.py -v
   ```

---

## 5. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words before starting Phase 6:
1. Why is splitting mid-function harmful for retrieval?
2. How do you decide a chunk's context header?
3. What happens when parsing fails?
