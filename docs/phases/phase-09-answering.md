# Phase 9: Answering Service & Citation Validation (Stretch)

**Mode:** `YOU` (citation validation + unit tests) + `PAIR` (prompts, `GeminiLLMClient`, answering service, CLI `ask`, prompt-injection check)  
**Scope:** Lean Phase 9 from [LEARNING_PATH.md](../LEARNING_PATH.md) (`FR-5.1`–`FR-5.5`, `FR-5.7`, `FR-5.8`, `FR-10.3`, `NFR-11`).

---

## 1. Concept Brief

- **Grounding & numbered citation handles:** Retrieved chunks are wrapped in numbered, delimited data blocks (`[1]`, `[2]`, ...) inside `<retrieved_context>`. The system prompt instructs the LLM to answer **only** from those blocks, cite inline by handle, and say *"Insufficient evidence"* when context is lacking (`FR-5.1`, `FR-5.2`).
- **Citation validation (`FR-5.7`):** Even strong LLMs occasionally hallucinate citation numbers like `[99]`. Post-processing (`validate_citations`) extracts all `[n]` markers, builds `ValidatedCitation` snapshots (with `file_path`, line range, `symbol_name`, snippet, and GitHub URL at `indexed_sha`), strips unknown handles from display text, and marks `partially_unsupported=True` whenever handles are dropped or a factual answer lacks citations.
- **Prompt-injection defense (`FR-5.8`, `NFR-11`):** Untrusted repository text (code, comments, READMEs) is never placed in `system_prompt`. Any closing delimiter like `</retrieved_context>` inside repo files is escaped, and the model receives **no tools** or network access.
- **Streaming without mid-stream retries:** `GeminiLLMClient.stream` yields SSE chunks progressively and retries transient failures **only before the first token**. If a failure happens mid-stream, `answer_question` returns `status="incomplete"` with the partial validated text instead of duplicating output.

---

## 2. What Was Built

1. **Versioned prompts & context builder (`PAIR`):**
   - [`answer_system_v1.txt`](../../backend/app/prompts/answer_system_v1.txt) & [`answer_user_v1.txt`](../../backend/app/prompts/answer_user_v1.txt)
   - [`prompts.py`](../../backend/app/services/answering/prompts.py) (`ANSWER_PROMPT_VERSION = "answer_v1"`, `format_context_block`, `build_answer_prompts`, `_sanitize_data_block`)
2. **Citation validation (`YOU`):**
   - [`citations.py`](../../backend/app/services/answering/citations.py) (`ValidatedCitation`, `ValidatedAnswer`, `validate_citations`)
   - [`unit/test_citations.py`](../../backend/tests/unit/test_citations.py) (4 unit tests)
3. **Gemini Flash LLM provider (`PAIR`):**
   - [`providers/llm/gemini.py`](../../backend/app/providers/llm/gemini.py) (`GeminiLLMClient` with `generate`, SSE `stream`, `BoundedSemaphore` concurrency cap, pre-first-token retry only)
   - [`unit/test_gemini_llm.py`](../../backend/tests/unit/test_gemini_llm.py) (4 unit tests)
4. **Answering service & CLI `ask` (`PAIR`):**
   - [`services/answering/service.py`](../../backend/app/services/answering/service.py) (`AnswerStatus`, `AnswerResult`, `answer_question`)
   - [`unit/test_answering_service.py`](../../backend/tests/unit/test_answering_service.py) (3 unit tests)
   - [`cli/__main__.py`](../../backend/app/cli/__main__.py) (`ask` subcommand with live streaming and `--fake-llm` flag)
5. **Prompt-injection fixture & security test (`PAIR`):**
   - [`eval/injection/README.md`](../../eval/injection/README.md) & [`eval/injection/app.py`](../../eval/injection/app.py)
   - [`security/test_prompt_injection.py`](../../backend/tests/security/test_prompt_injection.py) (`FR-10.3`)

---

## 3. Commands to Run

1. **Run the full test suite (unit + security + integration):**
   ```powershell
   python -m pytest backend/tests -v
   ```
2. **Verify CLI `ask` offline on an indexed repo (using `--fake-llm`, requires `EMBEDDING_API_KEY` + Postgres running):**
   ```powershell
   cd backend
   python -m app.cli ask https://github.com/psf/requests "How does Session prepare requests?" --fake-llm
   ```
3. **Verify CLI `ask` with real Gemini Flash (requires `LLM_API_KEY` and `LLM_MODEL=gemini-3.8-flash` in `.env`):**
   ```powershell
   cd backend
   python -m app.cli ask https://github.com/pallets/itsdangerous "How does TimestampSigner.unsign enforce max_age?"
   ```

---

## 4. Explain-Back Quiz (from [LEARNING_PATH.md](../LEARNING_PATH.md) §3)

Answer in your own words to mark **Phase 9** done:
1. **Why drop citations that were not supplied?**
2. **Why can't a planted README instruction do real damage here?**
