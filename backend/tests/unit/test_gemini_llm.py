"""Unit tests for GeminiLLMClient using httpx.MockTransport (no network)."""

import json
from collections.abc import Iterator

import httpx
import pytest

from app.core.errors import ErrorCode
from app.providers.errors import PermanentProviderError, TransientProviderError
from app.providers.llm.gemini import GeminiLLMClient


class _MidStreamFailStream(httpx.SyncByteStream):
    """Stream that emits one SSE event and then raises ReadError mid-stream."""

    def __init__(self, first_chunk: bytes) -> None:
        self._first_chunk = first_chunk

    def __iter__(self) -> Iterator[bytes]:
        yield self._first_chunk
        raise httpx.ReadError("simulated socket drop mid-stream")


def test_gemini_llm_generate_sends_system_instruction_and_parses_usage() -> None:
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "fake-llm-key"
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "Session uses adapters [1]."}]}}],
                "usageMetadata": {"promptTokenCount": 42, "candidatesTokenCount": 7},
                "modelVersion": "gemini-2.5-flash",
            },
        )

    client = GeminiLLMClient(
        api_key="fake-llm-key",
        model="gemini-2.5-flash",
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _sec: None,
    )
    try:
        res = client.generate(system_prompt="Follow rules.", user_prompt="Explain Session.")
        assert res.text == "Session uses adapters [1]."
        assert res.input_tokens == 42
        assert res.output_tokens == 7
        assert res.model == "gemini-2.5-flash"
        assert captured[0]["system_instruction"] == {"parts": [{"text": "Follow rules."}]}
    finally:
        client.close()


def test_gemini_llm_stream_retries_before_first_token_only() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503)
        sse_body = (
            'data: {"candidates":[{"content":{"parts":[{"text":"Hello "}]}}]}\n\n'
            'data: {"candidates":[{"content":{"parts":[{"text":"world [1]."}]}}]}\n\n'
        )
        return httpx.Response(200, text=sse_body)

    client = GeminiLLMClient(
        api_key="fake-llm-key",
        max_retries=2,
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )
    try:
        chunks = list(client.stream(system_prompt="Rules", user_prompt="Question"))
        assert chunks == ["Hello ", "world [1]."]
        assert attempts == 2
        assert len(sleeps) == 1
    finally:
        client.close()


def test_gemini_llm_stream_never_retries_after_first_token() -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        first = b'data: {"candidates":[{"content":{"parts":[{"text":"Partial "}]}}]}\n\n'
        return httpx.Response(200, stream=_MidStreamFailStream(first))

    client = GeminiLLMClient(
        api_key="fake-llm-key",
        max_retries=3,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _sec: None,
    )
    try:
        collected: list[str] = []
        with pytest.raises(TransientProviderError) as exc_info:
            for piece in client.stream(system_prompt="Rules", user_prompt="Question"):
                collected.append(piece)

        assert collected == ["Partial "]
        assert attempts == 1
        assert exc_info.value.code == ErrorCode.LLM_UNAVAILABLE
    finally:
        client.close()


def test_gemini_llm_generate_fails_fast_on_401() -> None:
    client = GeminiLLMClient(
        api_key="bad-key",
        max_retries=2,
        transport=httpx.MockTransport(lambda _r: httpx.Response(401)),
        sleep_fn=lambda _sec: None,
    )
    try:
        with pytest.raises(PermanentProviderError) as exc_info:
            client.generate(system_prompt="Rules", user_prompt="Question")
        assert exc_info.value.is_transient is False
        assert exc_info.value.code == ErrorCode.LLM_UNAVAILABLE
    finally:
        client.close()


def test_gemini_3_flash_sets_low_thinking_level_and_skips_thought_parts() -> None:
    captured_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        sse_body = (
            'data: {"candidates":[{"content":{"parts":[{"thought":true,"text":"internal"}]}}]}\n\n'
            'data: {"candidates":[{"content":{"parts":[{"text":"Verified answer [1]."}]}}]}\n\n'
        )
        return httpx.Response(200, text=sse_body)

    for model_id in ("gemini-3.8-flash", "gemini-3-flash-preview"):
        captured_payloads.clear()
        client = GeminiLLMClient(
            api_key="fake-llm-key",
            model=model_id,
            transport=httpx.MockTransport(handler),
            sleep_fn=lambda _sec: None,
        )
        try:
            chunks = list(client.stream(system_prompt="Rules", user_prompt="Question"))
            assert chunks == ["Verified answer [1]."]
            assert captured_payloads[0]["generationConfig"] == {
                "thinkingConfig": {"thinkingLevel": "LOW"}
            }
        finally:
            client.close()


def test_gemini_llm_fails_fast_on_daily_quota_and_caps_retry_delay() -> None:
    sleeps: list[float] = []
    attempts = 0

    def daily_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "message": "Generate content requests per day limit exceeded on Free Tier.",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}
                            ],
                        },
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "18222s",
                        },
                    ],
                }
            },
        )

    client = GeminiLLMClient(
        api_key="fake-llm-key",
        max_retries=4,
        transport=httpx.MockTransport(daily_handler),
        sleep_fn=sleeps.append,
    )
    try:
        with pytest.raises(PermanentProviderError) as exc_info:
            client.generate(system_prompt="Rules", user_prompt="Question")
        assert exc_info.value.is_transient is False
        assert attempts == 1
        assert sleeps == []
    finally:
        client.close()

    # Transient rate limits sleep up to the 65s safety cap rather than hours.
    client_rpm = GeminiLLMClient(
        api_key="fake-llm-key",
        max_retries=1,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                429,
                headers={"Retry-After": "999"},
                json={"error": {"message": "Rate limit per minute"}},
            )
        ),
        sleep_fn=sleeps.append,
    )
    try:
        with pytest.raises(TransientProviderError):
            client_rpm.generate(system_prompt="Rules", user_prompt="Question")
        assert sleeps == [65.0]
    finally:
        client_rpm.close()
