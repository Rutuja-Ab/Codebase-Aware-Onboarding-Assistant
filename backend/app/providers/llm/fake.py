"""Scripted offline fake LLM provider supporting streaming and failure injection."""

from collections.abc import Iterator

from app.core.errors import ErrorCode
from app.providers.errors import ProviderError, TransientProviderError
from app.providers.llm.base import LLMResponse


class FakeLLMClient:
    """Offline LLMClient returning scripted text and recording prompts."""

    def __init__(
        self,
        *,
        scripted_reply: str = "Fake grounded answer [1].",
        model: str = "fake-gemini-flash",
        chunk_size: int = 8,
        fail_with: ProviderError | None = None,
        fail_after_chunks: int | None = None,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        self.scripted_reply = scripted_reply
        self.model = model
        self.chunk_size = chunk_size
        self.fail_with = fail_with
        self.fail_after_chunks = fail_after_chunks
        self.recorded_calls: list[tuple[str, str]] = []

    def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        """Return the scripted reply or raise fail_with."""
        self.recorded_calls.append((system_prompt, user_prompt))
        if self.fail_with is not None:
            raise self.fail_with
        return LLMResponse(
            text=self.scripted_reply,
            model=self.model,
            input_tokens=max(1, len(user_prompt.split())),
            output_tokens=max(1, len(self.scripted_reply.split())),
        )

    def stream(self, *, system_prompt: str, user_prompt: str) -> Iterator[str]:
        """Yield scripted_reply in chunks, optionally injecting a pre- or mid-stream failure."""
        self.recorded_calls.append((system_prompt, user_prompt))
        if self.fail_with is not None and self.fail_after_chunks is None:
            raise self.fail_with

        chunks = [
            self.scripted_reply[idx : idx + self.chunk_size]
            for idx in range(0, len(self.scripted_reply), self.chunk_size)
        ]
        for index, piece in enumerate(chunks):
            if self.fail_after_chunks is not None and index >= self.fail_after_chunks:
                raise self.fail_with or TransientProviderError(
                    code=ErrorCode.LLM_UNAVAILABLE,
                    message="Simulated mid-stream LLM failure.",
                )
            yield piece
