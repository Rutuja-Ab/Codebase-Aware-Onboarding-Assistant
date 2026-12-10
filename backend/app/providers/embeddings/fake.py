"""Deterministic offline fake embedding provider for tests."""

import hashlib
import math
from collections.abc import Sequence

from app.core.config import DEFAULT_EMBEDDING_DIM
from app.providers.embeddings.base import validate_embedding_dimensions
from app.providers.errors import ProviderError


def _deterministic_unit_vector(text: str, dimension: int) -> list[float]:
    """Generate a reproducible unit-length float vector from text using SHA-256."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    raw: list[float] = []
    counter = 0
    while len(raw) < dimension:
        block = hashlib.sha256(digest + counter.to_bytes(4, "big")).digest()
        for idx in range(0, len(block), 2):
            if len(raw) >= dimension:
                break
            value = int.from_bytes(block[idx : idx + 2], "big", signed=True)
            raw.append(value / 32768.0)
        counter += 1

    norm = math.sqrt(sum(val * val for val in raw))
    if norm == 0.0:
        return [1.0] + [0.0] * (dimension - 1)
    return [val / norm for val in raw]


class FakeEmbeddingClient:
    """Offline EmbeddingClient returning deterministic vectors of configured dimension."""

    def __init__(
        self,
        *,
        dimension: int = DEFAULT_EMBEDDING_DIM,
        fail_with: ProviderError | None = None,
    ) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self._dimension = dimension
        self.fail_with = fail_with
        self.embedded_batches: list[list[str]] = []

    @property
    def dimension(self) -> int:
        """Configured embedding vector size."""
        return self._dimension

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Return deterministic unit vectors for each text, or raise fail_with."""
        if self.fail_with is not None:
            raise self.fail_with
        batch = list(texts)
        self.embedded_batches.append(batch)
        vectors = [_deterministic_unit_vector(item, self._dimension) for item in batch]
        validate_embedding_dimensions(vectors, self._dimension)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string deterministically."""
        return self.embed_texts([text])[0]
