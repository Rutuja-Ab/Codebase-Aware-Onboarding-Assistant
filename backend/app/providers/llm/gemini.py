"""Gemini REST LLM client supporting generate and SSE streaming (D5, API §10.2)."""

import json
import logging
import random
import threading
import time
from collections.abc import Callable, Iterator

import httpx

from app.core.errors import ErrorCode
from app.providers.errors import PermanentProviderError, TransientProviderError
from app.providers.gemini_rate_limit import (
    MAX_RATE_LIMIT_WAIT_SECONDS,
    extract_gemini_rate_limit_info,
)
from app.providers.llm.base import LLMResponse

logger = logging.getLogger(__name__)

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_DEFAULT_FLASH_MODEL = "gemini-3.8-flash"


class GeminiLLMClient:
    """LLMClient calling Gemini generateContent and streamGenerateContent (SSE)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = _DEFAULT_FLASH_MODEL,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        max_concurrency: int = 4,
        transport: httpx.BaseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("LLM_API_KEY must not be empty.")
        cleaned_model = model.strip().removeprefix("models/")
        if not cleaned_model:
            raise ValueError("LLM_MODEL must not be empty.")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive.")
        if max_retries < 0:
            raise ValueError("max_retries must be non-negative.")
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive.")

        self._api_key = api_key.strip()
        self._model = cleaned_model
        self._max_retries = max_retries
        self._sleep_fn = sleep_fn
        self._semaphore = threading.BoundedSemaphore(max_concurrency)
        self._client = httpx.Client(timeout=timeout_seconds, transport=transport)

    @property
    def model_name(self) -> str:
        """Configured Gemini LLM model identifier."""
        return self._model

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def generate(self, *, system_prompt: str, user_prompt: str) -> LLMResponse:
        """Generate a complete response with bounded pre-response retries."""
        url = f"{_GEMINI_API_BASE}/models/{self._model}:generateContent"
        payload = _build_payload(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=self._model,
        )
        headers = self._headers()

        with self._semaphore:
            last_error: TransientProviderError | None = None
            for attempt in range(self._max_retries + 1):
                try:
                    response = self._client.post(url, json=payload, headers=headers)
                except httpx.TimeoutException as exc:
                    last_error = TransientProviderError(
                        code=ErrorCode.UPSTREAM_TIMEOUT,
                        message="LLM request timed out.",
                    )
                    if attempt < self._max_retries:
                        self._sleep_backoff(attempt, retry_after=None)
                        continue
                    raise last_error from exc
                except httpx.RequestError as exc:
                    last_error = TransientProviderError(
                        code=ErrorCode.LLM_UNAVAILABLE,
                        message="Network error calling Gemini LLM API.",
                    )
                    if attempt < self._max_retries:
                        self._sleep_backoff(attempt, retry_after=None)
                        continue
                    raise last_error from exc

                if 200 <= response.status_code < 300:
                    return _parse_generate_response(response, fallback_model=self._model)

                if response.status_code == 429 or response.status_code >= 500:
                    retry_after, rate_limit_reason, is_daily_quota = (
                        extract_gemini_rate_limit_info(response)
                    )
                    if response.status_code == 429 and is_daily_quota:
                        logger.error(
                            "Gemini LLM daily quota exhausted (HTTP 429)%s",
                            f": {rate_limit_reason}" if rate_limit_reason else ".",
                        )
                        raise PermanentProviderError(
                            code=ErrorCode.LLM_UNAVAILABLE,
                            message="Gemini LLM daily quota exhausted (HTTP 429).",
                        )
                    last_error = TransientProviderError(
                        code=ErrorCode.LLM_UNAVAILABLE,
                        message=f"Gemini LLM API temporary failure (HTTP {response.status_code}).",
                        retry_after=int(retry_after) if retry_after is not None else None,
                    )
                    if attempt < self._max_retries:
                        self._sleep_backoff(attempt, retry_after=retry_after)
                        continue
                    raise last_error

                raise PermanentProviderError(
                    code=ErrorCode.LLM_UNAVAILABLE,
                    message=f"Gemini LLM API rejected request (HTTP {response.status_code}).",
                )

            assert last_error is not None
            raise last_error

    def stream(self, *, system_prompt: str, user_prompt: str) -> Iterator[str]:
        """Stream answer text chunks via SSE; retry only before the first token is yielded."""
        url = f"{_GEMINI_API_BASE}/models/{self._model}:streamGenerateContent?alt=sse"
        payload = _build_payload(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            model=self._model,
        )
        headers = self._headers()

        with self._semaphore:
            emitted_any = False
            last_error: TransientProviderError | None = None

            for attempt in range(self._max_retries + 1):
                try:
                    with self._client.stream(
                        "POST", url, json=payload, headers=headers
                    ) as response:
                        if response.status_code == 429 or response.status_code >= 500:
                            response.read()
                            retry_after, rate_limit_reason, is_daily_quota = (
                                extract_gemini_rate_limit_info(response)
                            )
                            if response.status_code == 429 and is_daily_quota:
                                logger.error(
                                    "Gemini LLM daily quota exhausted (HTTP 429)%s",
                                    f": {rate_limit_reason}" if rate_limit_reason else ".",
                                )
                                raise PermanentProviderError(
                                    code=ErrorCode.LLM_UNAVAILABLE,
                                    message="Gemini LLM daily quota exhausted (HTTP 429).",
                                )
                            last_error = TransientProviderError(
                                code=ErrorCode.LLM_UNAVAILABLE,
                                message=(
                                    f"Gemini LLM stream temporary failure "
                                    f"(HTTP {response.status_code})."
                                ),
                                retry_after=int(retry_after) if retry_after is not None else None,
                            )
                            if not emitted_any and attempt < self._max_retries:
                                self._sleep_backoff(attempt, retry_after=retry_after)
                                continue
                            raise last_error

                        if response.status_code >= 400:
                            response.read()
                            raise PermanentProviderError(
                                code=ErrorCode.LLM_UNAVAILABLE,
                                message=(
                                    f"Gemini LLM API rejected stream request "
                                    f"(HTTP {response.status_code})."
                                ),
                            )

                        for piece in _iter_sse_text_chunks(response):
                            emitted_any = True
                            yield piece
                        return
                except httpx.TimeoutException as exc:
                    last_error = TransientProviderError(
                        code=ErrorCode.UPSTREAM_TIMEOUT,
                        message="LLM stream request timed out.",
                    )
                    if not emitted_any and attempt < self._max_retries:
                        self._sleep_backoff(attempt, retry_after=None)
                        continue
                    raise last_error from exc
                except httpx.RequestError as exc:
                    last_error = TransientProviderError(
                        code=ErrorCode.LLM_UNAVAILABLE,
                        message="Network error during Gemini LLM stream.",
                    )
                    if not emitted_any and attempt < self._max_retries:
                        self._sleep_backoff(attempt, retry_after=None)
                        continue
                    raise last_error from exc

            if last_error is not None:
                raise last_error

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }

    def _sleep_backoff(self, attempt: int, *, retry_after: float | None) -> None:
        if retry_after is not None:
            self._sleep_fn(min(max(1.0, retry_after), MAX_RATE_LIMIT_WAIT_SECONDS))
            return
        base = 0.5 * (2**attempt)
        jitter = random.uniform(0.0, 0.25 * base)
        self._sleep_fn(base + jitter)


def _build_payload(
    *,
    system_prompt: str,
    user_prompt: str,
    model: str = _DEFAULT_FLASH_MODEL,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
    }
    if (model.startswith("gemini-3.") or model.startswith("gemini-3-")) and "tts" not in model:
        # Keep Time-To-First-Token low on Gemini 3.x reasoning Flash models.
        payload["generationConfig"] = {"thinkingConfig": {"thinkingLevel": "LOW"}}
    return payload


def _extract_candidate_text(payload: dict[str, object]) -> str:
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ""
    first = candidates[0]
    if not isinstance(first, dict):
        return ""
    content = first.get("content")
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if not isinstance(parts, list):
        return ""
    texts: list[str] = []
    for part in parts:
        if isinstance(part, dict):
            if part.get("thought") is True:
                continue
            value = part.get("text")
            if isinstance(value, str):
                texts.append(value)
    return "".join(texts)


def _parse_generate_response(response: httpx.Response, *, fallback_model: str) -> LLMResponse:
    data = response.json()
    if not isinstance(data, dict):
        raise PermanentProviderError(
            code=ErrorCode.LLM_UNAVAILABLE,
            message="Gemini LLM response payload must be a JSON object.",
        )

    text = _extract_candidate_text(data)
    if not text:
        raise PermanentProviderError(
            code=ErrorCode.LLM_UNAVAILABLE,
            message="Gemini LLM response contained no text.",
        )

    usage = data.get("usageMetadata")
    input_tokens = 0
    output_tokens = 0
    if isinstance(usage, dict):
        raw_in = usage.get("promptTokenCount")
        raw_out = usage.get("candidatesTokenCount")
        if isinstance(raw_in, int):
            input_tokens = raw_in
        if isinstance(raw_out, int):
            output_tokens = raw_out

    model_version = data.get("modelVersion")
    model_name = (
        model_version
        if isinstance(model_version, str) and model_version
        else fallback_model
    )
    return LLMResponse(
        text=text,
        model=model_name,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _iter_sse_text_chunks(response: httpx.Response) -> Iterator[str]:
    for raw_line in response.iter_lines():
        line = raw_line.strip()
        if not line or not line.startswith("data:"):
            continue
        raw_json = line[5:].strip()
        if not raw_json or raw_json == "[DONE]":
            continue
        try:
            payload = json.loads(raw_json)
        except ValueError as exc:
            raise PermanentProviderError(
                code=ErrorCode.LLM_UNAVAILABLE,
                message="Malformed SSE JSON payload from Gemini LLM API.",
            ) from exc
        if isinstance(payload, dict):
            piece = _extract_candidate_text(payload)
            if piece:
                yield piece
