"""Versioned prompt loading and delimited context-block assembly (FR-5.8, ARCHITECTURE §11.3-11.4)."""

from pathlib import Path

from app.services.retrieval.assembler import AssembledChunk, AssembledContext

ANSWER_PROMPT_VERSION = "answer_v1"
REWRITE_PROMPT_VERSION = "rewrite_v1"
GUIDE_PROMPT_VERSION = "guide_v1"

_PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
_SYSTEM_PROMPT_FILE = "answer_system_v1.txt"
_USER_PROMPT_FILE = "answer_user_v1.txt"
_REWRITE_SYSTEM_PROMPT_FILE = "rewrite_system_v1.txt"
_REWRITE_USER_PROMPT_FILE = "rewrite_user_v1.txt"
_GUIDE_SYSTEM_PROMPT_FILE = "guide_system_v1.txt"
_GUIDE_USER_PROMPT_FILE = "guide_user_v1.txt"


def load_prompt_file(filename: str) -> str:
    """Read a versioned prompt template from backend/app/prompts/."""
    path = _PROMPTS_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Prompt template not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def _sanitize_data_block(text: str) -> str:
    """Prevent untrusted repo text from spoofing XML data-block delimiters."""
    return (
        text.replace("<retrieved_context>", "<retrieved_context_escaped>")
        .replace("</retrieved_context>", "</retrieved_context_escaped>")
        .replace("<user_question>", "<user_question_escaped>")
        .replace("</user_question>", "</user_question_escaped>")
        .replace("<conversation_history>", "<conversation_history_escaped>")
        .replace("</conversation_history>", "</conversation_history_escaped>")
        .replace("<followup_question>", "<followup_question_escaped>")
        .replace("</followup_question>", "</followup_question_escaped>")
    )


def format_context_block(item: AssembledChunk) -> str:
    """Format one AssembledChunk as a numbered, delimited data block."""
    chunk = item.chunk
    header_parts = [f"[{item.handle}] source_type={chunk.source_type}"]
    if chunk.file_path:
        header_parts.append(f"file={chunk.file_path}")
    if chunk.start_line is not None and chunk.end_line is not None:
        header_parts.append(f"lines={chunk.start_line}-{chunk.end_line}")
    if chunk.qualified_symbol_name:
        header_parts.append(f"symbol={chunk.qualified_symbol_name}")
    elif chunk.symbol_name:
        header_parts.append(f"symbol={chunk.symbol_name}")
    if chunk.commit_sha:
        header_parts.append(f"commit={chunk.commit_sha}")
    if chunk.issue_number is not None:
        header_parts.append(f"issue=#{chunk.issue_number}")

    header = " ".join(header_parts)
    safe_text = _sanitize_data_block(chunk.text)
    return (
        f"--- BEGIN CHUNK [{item.handle}] ---\n"
        f"{header}\n"
        f"{safe_text}\n"
        f"--- END CHUNK [{item.handle}] ---"
    )


def build_answer_prompts(question: str, context: AssembledContext) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) keeping repo content strictly inside data blocks."""
    cleaned_question = question.strip()
    if not cleaned_question:
        raise ValueError("question must not be empty")

    system_prompt = load_prompt_file(_SYSTEM_PROMPT_FILE)
    user_template = load_prompt_file(_USER_PROMPT_FILE)

    if context.items:
        blocks = "\n\n".join(format_context_block(item) for item in context.items)
    else:
        blocks = "(no matching context chunks retrieved)"

    user_prompt = user_template.format(
        question=_sanitize_data_block(cleaned_question),
        context_blocks=blocks,
    )
    return system_prompt, user_prompt


def build_rewrite_prompts(
    history_turns: list[tuple[str, str]],
    followup_question: str,
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) to rewrite a follow-up question safely."""
    cleaned_question = followup_question.strip()
    if not cleaned_question:
        raise ValueError("followup_question must not be empty")

    system_prompt = load_prompt_file(_REWRITE_SYSTEM_PROMPT_FILE)
    user_template = load_prompt_file(_REWRITE_USER_PROMPT_FILE)

    formatted_turns = "\n".join(
        f"{role.upper()}: {_sanitize_data_block(content.strip())}"
        for role, content in history_turns
        if content.strip()
    )
    user_prompt = user_template.format(
        history_blocks=formatted_turns or "(empty)",
        question=_sanitize_data_block(cleaned_question),
    )
    return system_prompt, user_prompt


def build_guide_section_prompts(
    *,
    section_title: str,
    section_objective: str,
    context: AssembledContext,
) -> tuple[str, str]:
    """Build (system_prompt, user_prompt) for one onboarding guide section."""
    system_prompt = load_prompt_file(_GUIDE_SYSTEM_PROMPT_FILE)
    user_template = load_prompt_file(_GUIDE_USER_PROMPT_FILE)
    if context.items:
        blocks = "\n\n".join(format_context_block(item) for item in context.items)
    else:
        blocks = "(no matching context chunks retrieved)"

    user_prompt = user_template.format(
        section_title=section_title,
        section_objective=section_objective,
        context_blocks=blocks,
    )
    return system_prompt, user_prompt
