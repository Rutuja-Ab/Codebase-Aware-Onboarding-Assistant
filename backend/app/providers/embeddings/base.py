"""Embedding provider interface and dimension validation (NFR-17, API §10.3)."""

from collections.abc import Sequence
from typing import Protocol

from app.core.errors import ErrorCode
from app.providers.errors import PermanentProviderError


class EmbeddingClient(Protocol):
    """Abstract interface for text/code embedding providers."""

    @property
    def dimension(self) -> int:
        """Expected fixed vector length produced by this client."""
        ...

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of chunk texts, returning one vector per input."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embed a single search query string."""
        ...


def validate_embedding_dimensions(
    vectors: Sequence[Sequence[float]],
    expected_dim: int,
) -> None:
    """Raise PermanentProviderError if any returned vector does not match expected_dim."""
    for idx, vec in enumerate(vectors):
        if len(vec) != expected_dim:
            raise PermanentProviderError(
                code=ErrorCode.EMBEDDING_UNAVAILABLE,
                message=(
                    f"Embedding dimension mismatch at index {idx}: "
                    f"expected {expected_dim}, got {len(vec)}."
                ),
            )
