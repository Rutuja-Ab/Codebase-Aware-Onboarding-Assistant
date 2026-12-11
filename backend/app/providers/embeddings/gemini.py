"""Gemini REST embedding client with batching, retries, and dimension checks (D5, API §10.3)."""

import random
import time
from collections.abc import Callable, Sequence

import httpx

from app.core.config import DEFAULT_EMBEDDING_DIM
from app.core.errors import ErrorCode
from app.providers.embeddings.base import validate_embedding_dimensions
from app.providers.errors import PermanentProviderError, TransientProviderError

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_MAX_GEMINI_BATCH_REQUESTS = 100


class GeminiEmbeddingClient:
    """EmbeddingClient calling Gemini batchEmbedContents with outputDimensionality."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-embedding-001",
        dimension: int = DEFAULT_EMBEDDING_DIM,
        batch_size: int = 32,
        max_retries: int = 3,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("EMBEDDING_API_KEY must not be empty.")
        if dimension <= 0:
            raise ValueError("dimension must be positive.")
        if batch_size <= 0 or batch_size > _MAX_GEMINI_BATCH_REQUESTS:
            raise ValueError(f"batch_size must be between 1 and {_MAX_GEMINI_BATCH_REQUESTS}.")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative.")

        self._api_key = api_key.strip()
        self._model = model.removeprefix("models/")
        self._dimension = dimension
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._sleep_fn = sleep_fn
        self._client = httpx.Client(timeout=timeout_seconds, transport=transport)

    @property
    def dimension(self) -> int:
        """Expected fixed embedding vector size."""
        return self._dimension

    @property
    def model_name(self) -> str:
        """Configured Gemini embedding model identifier."""
        return self._model

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed document/code chunk texts in batches of batch_size."""
        if not texts:
            return []
        results: list[list[float]] = []
        items = list(texts)
        for start in range(0, len(items), self._batch_size):
            batch = items[start : start + self._batch_size]
            results.extend(self._embed_batch_with_retry(batch, task_type="RETRIEVAL_DOCUMENT"))
        return results

    def embed_query(self, text: str) -> list[float]:
        """Embed a single search query using RETRIEVAL_QUERY task type."""
        return self._embed_batch_with_retry([text], task_type="RETRIEVAL_QUERY")[0]

    def _embed_batch_with_retry(
        self,
        batch: list[str],
        *,
        task_type: str,
    ) -> list[list[float]]:
        url = f"{_GEMINI_API_BASE}/models/{self._model}:batchEmbedContents"
        payload = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": task_type,
                    "outputDimensionality": self._dimension,
                }
                for text in batch
            ]
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }

        last_error: TransientProviderError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = self._client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                last_error = TransientProviderError(
                    code=ErrorCode.UPSTREAM_TIMEOUT,
                    message="Embedding request timed out.",
                )
                if attempt < self._max_retries:
                    self._sleep_backoff(attempt, retry_after=None)
                    continue
                raise last_error from exc
            except httpx.RequestError as exc:
                last_error = TransientProviderError(
                    code=ErrorCode.EMBEDDING_UNAVAILABLE,
                    message="Network error calling Gemini embedding API.",
                )
                if attempt < self._max_retries:
                    self._sleep_backoff(attempt, retry_after=None)
                    continue
                raise last_error from exc

            if 200 <= response.status_code < 300:
                return self._parse_vectors(response, expected_count=len(batch))

            if response.status_code == 429 or response.status_code >= 500:
                raw_retry = response.headers.get("Retry-After")
                retry_after = int(raw_retry) if raw_retry and raw_retry.isdigit() else None
                last_error = TransientProviderError(
                    code=ErrorCode.EMBEDDING_UNAVAILABLE,
                    message=f"Gemini embedding API temporary failure (HTTP {response.status_code}).",
                    retry_after=retry_after,
                )
                if attempt < self._max_retries:
                    self._sleep_backoff(attempt, retry_after=retry_after)
                    continue
                raise last_error

            raise PermanentProviderError(
                code=ErrorCode.EMBEDDING_UNAVAILABLE,
                message=f"Gemini embedding API rejected request (HTTP {response.status_code}).",
            )

        assert last_error is not None
        raise last_error

    def _sleep_backoff(self, attempt: int, *, retry_after: int | None) -> None:
        if retry_after is not None:
            self._sleep_fn(float(max(1, retry_after)))
            return
        base = 0.5 * (2**attempt)
        jitter = random.uniform(0.0, 0.25 * base)
        self._sleep_fn(base + jitter)

    def _parse_vectors(
        self,
        response: httpx.Response,
        *,
        expected_count: int,
    ) -> list[list[float]]:
        data = response.json()
        raw_embeddings = data.get("embeddings") if isinstance(data, dict) else None
        if not isinstance(raw_embeddings, list) or len(raw_embeddings) != expected_count:
            raise PermanentProviderError(
                code=ErrorCode.EMBEDDING_UNAVAILABLE,
                message="Gemini embedding response count mismatch.",
            )

        vectors: list[list[float]] = []
        for item in raw_embeddings:
            values = item.get("values") if isinstance(item, dict) else None
            if not isinstance(values, list):
                raise PermanentProviderError(
                    code=ErrorCode.EMBEDDING_UNAVAILABLE,
                    message="Gemini embedding response missing vector values.",
                )
            vectors.append([float(x) for x in values])

        validate_embedding_dimensions(vectors, self._dimension)
        return vectors
