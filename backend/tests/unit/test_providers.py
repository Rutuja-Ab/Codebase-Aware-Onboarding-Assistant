"""Unit tests for provider interfaces, error taxonomy, and deterministic fakes."""

import tarfile
from pathlib import Path

import pytest

from app.core.errors import ErrorCode
from app.providers.embeddings.base import validate_embedding_dimensions
from app.providers.embeddings.fake import FakeEmbeddingClient
from app.providers.errors import PermanentProviderError, TransientProviderError
from app.providers.github.base import RepoMetadata
from app.providers.github.fake import FakeGitHubClient, FakeRepoFixture
from app.providers.llm.fake import FakeLLMClient


def test_fake_embedding_client_is_deterministic_and_fixed_dimension() -> None:
    client = FakeEmbeddingClient()
    v1 = client.embed_query("how does auth work?")
    v2 = client.embed_query("how does auth work?")
    v3 = client.embed_query("different query")

    assert len(v1) == 768
    assert v1 == v2
    assert v1 != v3
    assert len(client.embedded_batches) == 3


def test_validate_embedding_dimensions_rejects_mismatch() -> None:
    with pytest.raises(PermanentProviderError) as exc_info:
        validate_embedding_dimensions([[0.1, 0.2]], expected_dim=768)

    assert exc_info.value.is_transient is False
    assert exc_info.value.code == ErrorCode.EMBEDDING_UNAVAILABLE


def test_fake_llm_client_generate_stream_and_failure_modes() -> None:
    client = FakeLLMClient(scripted_reply="Hello [1] world", chunk_size=5)
    resp = client.generate(system_prompt="sys", user_prompt="usr")
    assert resp.text == "Hello [1] world"
    assert client.recorded_calls[-1] == ("sys", "usr")

    streamed = list(client.stream(system_prompt="sys", user_prompt="q"))
    assert "".join(streamed) == "Hello [1] world"

    failing = FakeLLMClient(
        scripted_reply="Hello world",
        chunk_size=5,
        fail_with=TransientProviderError(code=ErrorCode.LLM_UNAVAILABLE, message="timeout"),
        fail_after_chunks=1,
    )
    stream = failing.stream(system_prompt="sys", user_prompt="q")
    assert next(stream) == "Hello"
    with pytest.raises(TransientProviderError) as exc_info:
        next(stream)
    assert exc_info.value.is_transient is True


def test_fake_github_client_metadata_private_missing_and_archive(tmp_path: Path) -> None:
    fixture = FakeRepoFixture(
        metadata=RepoMetadata(
            owner="psf",
            name="requests",
            default_branch="main",
            is_private=False,
            size_kb=120,
            head_sha="a" * 40,
        ),
        files={"README.md": b"# Requests\n", "src/api.py": b"def get(): pass\n"},
    )
    private_fixture = FakeRepoFixture(
        metadata=RepoMetadata(
            owner="acme",
            name="secret",
            default_branch="main",
            is_private=True,
            size_kb=10,
            head_sha="b" * 40,
        ),
        files={},
    )
    client = FakeGitHubClient({("psf", "requests"): fixture, ("acme", "secret"): private_fixture})

    meta = client.get_repo_metadata(owner="psf", name="requests")
    assert meta.head_sha == "a" * 40

    archive_path = client.download_archive(
        owner="psf",
        name="requests",
        sha=meta.head_sha,
        dest_path=tmp_path / "repo.tar.gz",
    )
    with tarfile.open(archive_path, "r:gz") as tar:
        names = tar.getnames()
    assert f"psf-requests-{'a' * 7}/README.md" in names
    assert f"psf-requests-{'a' * 7}/src/api.py" in names

    with pytest.raises(PermanentProviderError) as missing_exc:
        client.get_repo_metadata(owner="unknown", name="repo")
    assert missing_exc.value.code == ErrorCode.REPO_NOT_FOUND_ON_GITHUB

    with pytest.raises(PermanentProviderError) as private_exc:
        client.get_repo_metadata(owner="acme", name="secret")
    assert private_exc.value.code == ErrorCode.REPO_NOT_PUBLIC
