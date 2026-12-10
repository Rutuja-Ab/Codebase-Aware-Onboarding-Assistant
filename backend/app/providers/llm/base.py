"""LLM provider interface (NFR-17, API §10.2)."""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """Completed non-streamed LLM generation result."""

    text: str
    model: str
    input_tokens: int
    output_tokens: int


class LLMClient(Protocol):
    """Abstract interface for streamed and non-streamed LLM generation."""

    def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        """Generate a complete response for non-streamed tasks (e.g. query rewrite)."""
        ...

    def stream(self, *, system_prompt: str, user_prompt: str) -> Iterator[str]:
        """Yield response text chunks progressively for streamed Q&A."""
        ...
