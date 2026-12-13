"""Follow-up question rewriting for multi-turn retrieval (FR-5.5, D9)."""

from collections.abc import Sequence

from app.providers.llm.base import LLMClient
from app.services.answering.prompts import build_rewrite_prompts


def rewrite_followup_question(
    *,
    question: str,
    history_turns: Sequence[tuple[str, str]],
    llm: LLMClient,
) -> str:
    """Rewrite a follow-up into a standalone search query when prior turns exist."""
    cleaned = question.strip()
    if not cleaned or not history_turns:
        return cleaned

    system_prompt, user_prompt = build_rewrite_prompts(list(history_turns), cleaned)
    response = llm.generate(system_prompt=system_prompt, user_prompt=user_prompt)
    collapsed = " ".join(response.text.splitlines()).strip()
    rewritten = collapsed.strip('"').strip("'").strip()
    return rewritten or cleaned
