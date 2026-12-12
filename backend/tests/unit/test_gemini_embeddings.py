"""Unit tests for GeminiEmbeddingClient using httpx.MockTransport (no network)."""

import json

import httpx
import pytest

from app.core.errors import ErrorCode
from app.providers.embeddings.gemini import GeminiEmbeddingClient
from app.providers.errors import PermanentProviderError, TransientProviderError


def test_gemini_embed_texts_batches_and_sets_output_dimensionality() -> None:
    captured_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "fake-key"
        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        count = len(body["requests"])
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [0.25] * 768} for _ in range(count)]},
        )

    client = GeminiEmbeddingClient(
        api_key="fake-key",
        model="gemini-embedding-001",
        dimension=768,
        batch_size=2,
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _sec: None,
    )
    try:
        vectors = client.embed_texts(["a", "b", "c"])
        assert len(vectors) == 3
        assert all(len(v) == 768 for v in vectors)
        assert len(captured_payloads) == 2
        assert len(captured_payloads[0]["requests"]) == 2  # type: ignore[arg-type]
        assert len(captured_payloads[1]["requests"]) == 1  # type: ignore[arg-type]
        first_req = captured_payloads[0]["requests"][0]  # type: ignore[index]
        assert first_req["outputDimensionality"] == 768
        assert first_req["taskType"] == "RETRIEVAL_DOCUMENT"

        q_vec = client.embed_query("how does auth work?")
        assert len(q_vec) == 768
        q_req = captured_payloads[-1]["requests"][0]  # type: ignore[index]
        assert q_req["taskType"] == "RETRIEVAL_QUERY"
    finally:
        client.close()


def test_gemini_retries_on_429_and_5xx_then_succeeds() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        if attempts == 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"embeddings": [{"values": [0.5] * 768}]})

    client = GeminiEmbeddingClient(
        api_key="fake-key",
        max_retries=2,
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )
    try:
        vec = client.embed_query("retry test")
        assert len(vec) == 768
        assert attempts == 3
        assert sleeps[0] == 2.0
        assert len(sleeps) == 2
    finally:
        client.close()


def test_gemini_fails_fast_on_401_and_dimension_mismatch() -> None:
    bad_key_client = GeminiEmbeddingClient(
        api_key="fake-key",
        max_retries=2,
        transport=httpx.MockTransport(lambda _r: httpx.Response(401)),
        sleep_fn=lambda _sec: None,
    )
    try:
        with pytest.raises(PermanentProviderError) as auth_exc:
            bad_key_client.embed_query("test")
        assert auth_exc.value.is_transient is False
        assert auth_exc.value.code == ErrorCode.EMBEDDING_UNAVAILABLE
    finally:
        bad_key_client.close()

    wrong_dim_client = GeminiEmbeddingClient(
        api_key="fake-key",
        dimension=768,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"embeddings": [{"values": [0.1, 0.2]}]})
        ),
        sleep_fn=lambda _sec: None,
    )
    try:
        with pytest.raises(PermanentProviderError, match="dimension mismatch"):
            wrong_dim_client.embed_query("test")
    finally:
        wrong_dim_client.close()


def test_gemini_raises_transient_after_exhausting_retries() -> None:
    client = GeminiEmbeddingClient(
        api_key="fake-key",
        max_retries=1,
        transport=httpx.MockTransport(lambda _r: httpx.Response(503)),
        sleep_fn=lambda _sec: None,
    )
    try:
        with pytest.raises(TransientProviderError) as exc_info:
            client.embed_query("test")
        assert exc_info.value.is_transient is True
    finally:
        client.close()


def test_gemini_parses_json_retry_delay_and_uses_rate_limit_backoff() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(
                429,
                json={
                    "error": {
                        "code": 429,
                        "status": "RESOURCE_EXHAUSTED",
                        "details": [
                            {
                                "@type": "type.googleapis.com/google.rpc.RetryInfo",
                                "retryDelay": "24.5s",
                            }
                        ],
                    }
                },
            )
        if attempts == 2:
            return httpx.Response(429)
        return httpx.Response(200, json={"embeddings": [{"values": [0.5] * 768}]})

    client = GeminiEmbeddingClient(
        api_key="fake-key",
        max_retries=3,
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )
    try:
        vec = client.embed_query("rate limit delay test")
        assert len(vec) == 768
        assert attempts == 3
        assert sleeps[0] == 24.5
        assert 30.0 <= sleeps[1] <= 32.0
    finally:
        client.close()


def test_gemini_min_interval_paces_consecutive_batches() -> None:
    sleeps: list[float] = []
    now = 100.0

    def fake_clock() -> float:
        return now

    def fake_sleep(seconds: float) -> None:
        nonlocal now
        sleeps.append(seconds)
        now += seconds

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        count = len(body["requests"])
        return httpx.Response(
            200,
            json={"embeddings": [{"values": [0.1] * 768} for _ in range(count)]},
        )

    client = GeminiEmbeddingClient(
        api_key="fake-key",
        batch_size=1,
        min_interval_seconds=1.5,
        transport=httpx.MockTransport(handler),
        sleep_fn=fake_sleep,
        clock_fn=fake_clock,
    )
    try:
        vectors = client.embed_texts(["first", "second", "third"])
        assert len(vectors) == 3
        assert sleeps == [1.5, 1.5]
    finally:
        client.close()


def test_gemini_fails_fast_on_daily_quota_exhaustion() -> None:
    attempts = 0
    sleeps: list[float] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": 429,
                    "message": "You exceeded your current quota.",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {"quotaId": "EmbedContentRequestsPerDayPerProjectPerModel-FreeTier"}
                            ],
                        }
                    ],
                }
            },
        )

    client = GeminiEmbeddingClient(
        api_key="fake-key",
        max_retries=3,
        transport=httpx.MockTransport(handler),
        sleep_fn=sleeps.append,
    )
    try:
        with pytest.raises(PermanentProviderError, match="daily quota exhausted"):
            client.embed_query("daily limit test")
        assert attempts == 1
        assert sleeps == []
    finally:
        client.close()
