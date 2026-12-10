"""Unit tests for startup configuration validation (ARCHITECTURE §12, API §12)."""

import pytest

from app.core.config import (
    DEFAULT_CHUNK_MAX_TOKENS,
    DEFAULT_EMBEDDING_DIM,
    ConfigError,
    load_settings,
)


def _base_dev_env() -> dict[str, str]:
    return {
        "APP_ENV": "dev",
        "APP_BASE_URL": "http://localhost:8000/",
        "DATABASE_URL": "postgresql://user:pass@localhost:5432/rag",
    }


def test_load_settings_valid_dev_defaults() -> None:
    settings = load_settings(env=_base_dev_env())

    assert settings.app_env == "dev"
    assert settings.app_base_url == "http://localhost:8000"
    assert settings.enable_api_docs is True
    assert settings.embedding_dim == DEFAULT_EMBEDDING_DIM
    assert settings.chunk_max_tokens == DEFAULT_CHUNK_MAX_TOKENS
    assert settings.max_repos_per_user == 3
    assert settings.max_source_files == 2000


@pytest.mark.parametrize("missing_key", ["APP_ENV", "APP_BASE_URL", "DATABASE_URL"])
def test_load_settings_missing_required_fails_fast(missing_key: str) -> None:
    env = _base_dev_env()
    del env[missing_key]

    with pytest.raises(ConfigError, match=missing_key):
        load_settings(env=env)


def test_load_settings_invalid_app_env_fails_fast() -> None:
    env = _base_dev_env()
    env["APP_ENV"] = "staging"

    with pytest.raises(ConfigError, match="APP_ENV"):
        load_settings(env=env)


def test_load_settings_invalid_embedding_dim_fails_fast() -> None:
    env = _base_dev_env()
    env["EMBEDDING_DIM"] = "0"

    with pytest.raises(ConfigError, match="EMBEDDING_DIM"):
        load_settings(env=env)


def test_load_settings_chunk_tokens_below_embedding_limit() -> None:
    env = _base_dev_env()
    env["CHUNK_MAX_TOKENS"] = "2048"

    with pytest.raises(ConfigError, match="CHUNK_MAX_TOKENS"):
        load_settings(env=env)


def test_load_settings_prod_requires_secrets_and_disables_docs() -> None:
    env = _base_dev_env()
    env["APP_ENV"] = "prod"

    with pytest.raises(ConfigError, match="Missing required production variables"):
        load_settings(env=env)

    env.update(
        {
            "SESSION_SECRET": "fake-test-session-secret",
            "TOKEN_ENCRYPTION_KEY": "fake-test-encryption-key",
            "IP_HASH_SALT": "fake-test-ip-salt",
            "GITHUB_OAUTH_CLIENT_ID": "fake-client-id",
            "GITHUB_OAUTH_CLIENT_SECRET": "fake-client-secret",
            "GITHUB_OAUTH_REDIRECT_URL": "https://example.com/api/v1/auth/github/callback",
            "LLM_API_KEY": "fake-llm-key",
            "EMBEDDING_API_KEY": "fake-embedding-key",
        }
    )
    prod_settings = load_settings(env=env)
    assert prod_settings.enable_api_docs is False

    env["ENABLE_API_DOCS"] = "true"
    with pytest.raises(ConfigError, match="ENABLE_API_DOCS"):
        load_settings(env=env)
