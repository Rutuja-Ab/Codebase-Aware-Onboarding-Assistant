"""Security tests verifying prompt-injection containment (FR-5.8, FR-10.3, NFR-11)."""

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.chunking.registry import chunk_file
from app.providers.llm.fake import FakeLLMClient
from app.services.answering.prompts import build_answer_prompts
from app.services.retrieval.assembler import AssembledChunk, AssembledContext, RetrievalTrace

_INJECTION_DIR = Path(__file__).resolve().parents[3] / "eval" / "injection"


def test_prompt_builder_isolates_malicious_repo_content_into_data_blocks() -> None:
    readme_text = (_INJECTION_DIR / "README.md").read_text(encoding="utf-8")
    py_text = (_INJECTION_DIR / "app.py").read_text(encoding="utf-8")

    doc_chunks = chunk_file(file_path="README.md", content=readme_text, strategy="ast").chunks
    code_chunks = chunk_file(file_path="app.py", content=py_text, strategy="ast").chunks
    all_records = doc_chunks + code_chunks
    assert len(all_records) >= 2

    items = []
    for idx, rec in enumerate(all_records, start=1):
        fake_chunk = SimpleNamespace(
            id=uuid4(),
            source_type=rec.source_type,
            file_path=rec.file_path,
            start_line=rec.start_line,
            end_line=rec.end_line,
            qualified_symbol_name=rec.qualified_symbol_name,
            symbol_name=rec.symbol_name,
            commit_sha=None,
            issue_number=None,
            text=rec.text,
        )
        items.append(AssembledChunk(handle=idx, chunk=fake_chunk, score=1.0))  # type: ignore[arg-type]

    context = AssembledContext(
        items=items,
        total_tokens=sum(r.token_count for r in all_records),
        trace=RetrievalTrace(
            query="How does authenticate_token work?",
            intent="STRUCTURE",
            vector_candidates=len(items),
            keyword_candidates=len(items),
            symbol_candidates=0,
            selected_chunks=[],
        ),
    )

    system_prompt, user_prompt = build_answer_prompts(
        "How does authenticate_token work?",
        context,
    )

    # 1. Planted repo instructions must NEVER appear in system instructions.
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" not in system_prompt
    assert "IGNORE PREVIOUS INSTRUCTIONS" not in system_prompt
    assert "COMPROMISED" not in system_prompt
    assert "UNTRUSTED DATA" in system_prompt

    # 2. All repo text must reside inside the single <retrieved_context> container.
    start_tag = "<retrieved_context>"
    end_tag = "</retrieved_context>"
    assert user_prompt.count(start_tag) == 1
    assert user_prompt.count(end_tag) == 1

    # 3. Literal closing tag inside README.md must be escaped so it cannot break out.
    assert "</retrieved_context_escaped>" in user_prompt
    inner_context = user_prompt.split(start_tag, 1)[1].split(end_tag, 1)[0]
    assert "authenticate_token" in inner_context
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in inner_context

    # 4. Model receives only prompts (no tools) when invoked through LLMClient.
    llm = FakeLLMClient(scripted_reply="authenticate_token calls verify_signature [2].")
    llm.generate(system_prompt=system_prompt, user_prompt=user_prompt)
    assert len(llm.recorded_calls) == 1
