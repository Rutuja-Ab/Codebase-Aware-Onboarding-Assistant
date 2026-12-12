"""Gemini REST embedding client with batching, retries, and dimension checks (D5, API §10.3)."""

import logging
import random
import re
import time
from collections.abc import Callable, Sequence

import httpx

from app.core.config import DEFAULT_EMBEDDING_DIM
from app.core.errors import ErrorCode
from app.providers.embeddings.base import validate_embedding_dimensions
from app.providers.errors import PermanentProviderError, TransientProviderError

logger = logging.getLogger(__name__)

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_MAX_GEMINI_BATCH_REQUESTS = 100
_MIN_RATE_LIMIT_RETRIES = 6
_RETRY_DELAY_RE = re.compile(r"^(\d+(?:\.\d+)?)s$")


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
        min_interval_seconds: float = 0.0,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("EMBEDDING_API_KEY must not be empty.")
        if dimension <= 0:
            raise ValueError("dimension must be positive.")
        if batch_size <= 0 or batch_size > _MAX_GEMINI_BATCH_REQUESTS:
            raise ValueError(f"batch_size must be between 1 and {_MAX_GEMINI_BATCH_REQUESTS}.")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative.")
        if min_interval_seconds < 0:
            raise ValueError("min_interval_seconds must be non-negative.")

        self._api_key = api_key.strip()
        self._model = model.removeprefix("models/")
        self._dimension = dimension
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._min_interval_seconds = min_interval_seconds
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._last_request_at: float | None = None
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

        transient_attempt = 0
        rate_limit_attempt = 0
        max_rate_limit_retries = (
            0 if self._max_retries == 0 else max(self._max_retries, _MIN_RATE_LIMIT_RETRIES)
        )

        while True:
            self._pace_requests()
            try:
                response = self._client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                last_error = TransientProviderError(
                    code=ErrorCode.UPSTREAM_TIMEOUT,
                    message="Embedding request timed out.",
                )
                if transient_attempt < self._max_retries:
                    self._sleep_backoff(transient_attempt, retry_after=None, is_rate_limit=False)
                    transient_attempt += 1
                    continue
                raise last_error from exc
            except httpx.RequestError as exc:
                last_error = TransientProviderError(
                    code=ErrorCode.EMBEDDING_UNAVAILABLE,
                    message="Network error calling Gemini embedding API.",
                )
                if transient_attempt < self._max_retries:
                    self._sleep_backoff(transient_attempt, retry_after=None, is_rate_limit=False)
                    transient_attempt += 1
                    continue
                raise last_error from exc

            if 200 <= response.status_code < 300:
                return self._parse_vectors(response, expected_count=len(batch))

            if response.status_code == 429:
                retry_after, rate_limit_reason, is_daily_quota = _extract_rate_limit_info(response)
                if is_daily_quota:
                    logger.error(
                        "Gemini embedding daily quota exhausted (HTTP 429)%s",
                        f": {rate_limit_reason}" if rate_limit_reason else ".",
                    )
                    raise PermanentProviderError(
                        code=ErrorCode.EMBEDDING_UNAVAILABLE,
                        message="Gemini embedding daily quota exhausted (HTTP 429).",
                    )
                last_error = TransientProviderError(
                    code=ErrorCode.EMBEDDING_UNAVAILABLE,
                    message="Gemini embedding API temporary failure (HTTP 429).",
                    retry_after=int(retry_after) if retry_after is not None else None,
                )
                if rate_limit_attempt < max_rate_limit_retries:
                    delay = self._compute_backoff_delay(
                        rate_limit_attempt,
                        retry_after=retry_after,
                        is_rate_limit=True,
                    )
                    rate_limit_attempt += 1
                    logger.warning(
                        "Gemini embedding rate-limited (HTTP 429); sleeping %.1fs (retry %d/%d)%s",
                        delay,
                        rate_limit_attempt,
                        max_rate_limit_retries,
                        f": {rate_limit_reason}" if rate_limit_reason else ".",
                    )
                    self._sleep_fn(delay)
                    continue
                raise last_error

            if response.status_code >= 500:
                retry_after = _extract_retry_after_seconds(response)
                last_error = TransientProviderError(
                    code=ErrorCode.EMBEDDING_UNAVAILABLE,
                    message=f"Gemini embedding API temporary failure (HTTP {response.status_code}).",
                    retry_after=int(retry_after) if retry_after is not None else None,
                )
                if transient_attempt < self._max_retries:
                    self._sleep_backoff(
                        transient_attempt,
                        retry_after=retry_after,
                        is_rate_limit=False,
                    )
                    transient_attempt += 1
                    continue
                raise last_error

            raise PermanentProviderError(
                code=ErrorCode.EMBEDDING_UNAVAILABLE,
                message=f"Gemini embedding API rejected request (HTTP {response.status_code}).",
            )

    def _pace_requests(self) -> None:
        if self._min_interval_seconds > 0.0 and self._last_request_at is not None:
            elapsed = self._clock_fn() - self._last_request_at
            remaining = self._min_interval_seconds - elapsed
            if remaining > 0.0:
                self._sleep_fn(remaining)
        self._last_request_at = self._clock_fn()

    def _compute_backoff_delay(
        self,
        attempt: int,
        *,
        retry_after: float | None,
        is_rate_limit: bool,
    ) -> float:
        if retry_after is not None:
            return max(1.0, retry_after)
        if is_rate_limit:
            # Free-tier Gemini RPM/TPM limits reset on ~60s windows, so short sub-second retries fail.
            base = min(65.0, 15.0 * (2**attempt))
            return base + random.uniform(0.0, 2.0)
        base = 0.5 * (2**attempt)
        return base + random.uniform(0.0, 0.25 * base)

    def _sleep_backoff(
        self,
        attempt: int,
        *,
        retry_after: float | None,
        is_rate_limit: bool,
    ) -> float:
        delay = self._compute_backoff_delay(
            attempt,
            retry_after=retry_after,
            is_rate_limit=is_rate_limit,
        )
        self._sleep_fn(delay)
        return delay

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


def _extract_retry_after_seconds(response: httpx.Response) -> float | None:
    """Read retry delay from Retry-After header or Gemini error.details[].retryDelay."""
    retry_after, _reason, _is_daily = _extract_rate_limit_info(response)
    return retry_after


def _extract_rate_limit_info(
    response: httpx.Response,
) -> tuple[float | None, str | None, bool]:
    """Extract retry delay, quota reason (including quotaId), and whether daily quota ran out."""
    retry_after: float | None = None
    raw_retry = response.headers.get("Retry-After")
    if raw_retry:
        stripped = raw_retry.strip()
        if stripped.isdigit():
            retry_after = float(int(stripped))

    try:
        payload = response.json()
    except ValueError:
        return retry_after, None, False

    if not isinstance(payload, dict):
        return retry_after, None, False
    error = payload.get("error")
    if not isinstance(error, dict):
        return retry_after, None, False

    quota_ids: list[str] = []
    details = error.get("details")
    if isinstance(details, list):
        for detail in details:
            if not isinstance(detail, dict):
                continue
            raw_delay = detail.get("retryDelay")
            if retry_after is None and isinstance(raw_delay, str):
                match = _RETRY_DELAY_RE.match(raw_delay.strip())
                if match:
                    retry_after = float(match.group(1))
            violations = detail.get("violations")
            if isinstance(violations, list):
                for violation in violations:
                    if isinstance(violation, dict):
                        qid = violation.get("quotaId")
                        if isinstance(qid, str) and qid.strip():
                            quota_ids.append(qid.strip())

    raw_msg = error.get("message")
    msg_summary = " ".join(raw_msg.split())[:200] if isinstance(raw_msg, str) and raw_msg.strip() else None
    is_daily_quota = any("perday" in qid.lower() for qid in quota_ids) or (
        msg_summary is not None and "per day" in msg_summary.lower()
    )

    if quota_ids and msg_summary:
        reason_text: str | None = f"[{', '.join(quota_ids)}] {msg_summary}"
    elif quota_ids:
        reason_text = f"[{', '.join(quota_ids)}]"
    else:
        reason_text = msg_summary

    return retry_after, reason_text, is_daily_quota
