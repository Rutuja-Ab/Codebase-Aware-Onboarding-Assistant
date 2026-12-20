"""Application configuration loaded from environment variables and validated at startup."""

import os
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

DEFAULT_EMBEDDING_DIM = 768
DEFAULT_CHUNK_MAX_TOKENS = 512
EMBEDDING_INPUT_TOKEN_LIMIT = 2048
_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


class AppEnv(StrEnum):
    """Supported deployment environments."""

    DEV = "dev"
    TEST = "test"
    PROD = "prod"


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


class Settings(BaseModel):
    """Validated runtime settings matching ARCHITECTURE §12 and API §12."""

    # App
    app_env: AppEnv
    app_base_url: str
    log_level: str = "INFO"
    trusted_proxy_hops: int = Field(default=0, ge=0)
    enable_api_docs: bool | None = None

    # Database
    database_url: str
    db_pool_size: int = Field(default=5, gt=0)
    db_max_overflow: int = Field(default=5, ge=0)
    db_ssl_require: bool = False

    # Secrets (required in prod; optional in dev/test before auth/provider phases)
    session_secret: str | None = None
    token_encryption_key: str | None = None
    ip_hash_salt: str | None = None

    # GitHub
    github_oauth_client_id: str | None = None
    github_oauth_client_secret: str | None = None
    github_oauth_redirect_url: str | None = None
    github_server_token: str | None = None
    github_api_version: str = "2022-11-28"
    github_max_commit_detail_calls: int = Field(default=100, gt=0)

    # LLM
    llm_provider: str = "gemini"
    llm_api_key: str | None = None
    llm_model: str = ""
    llm_timeout_seconds: int = Field(default=30, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)
    llm_max_concurrency: int = Field(default=4, gt=0)

    # Embeddings
    embedding_provider: str = "gemini"
    embedding_api_key: str | None = None
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = Field(default=DEFAULT_EMBEDDING_DIM, gt=0)
    embed_batch_size: int = Field(default=32, gt=0)
    embed_concurrency: int = Field(default=4, gt=0)
    embed_max_retries: int = Field(default=3, ge=0)

    # Limits (NFR-13)
    max_repos_per_user: int = Field(default=3, gt=0)
    max_questions_per_day: int = Field(default=50, gt=0)
    max_guides_per_day: int = Field(default=5, gt=0)
    max_anon_questions_per_ip_per_day: int = Field(default=10, gt=0)
    max_global_questions_per_day: int | None = Field(default=None, ge=0)
    reindex_cooldown_minutes: int = Field(default=60, gt=0)
    max_source_files: int = Field(default=2000, gt=0)
    max_source_mb: int = Field(default=50, gt=0)
    max_commits: int = Field(default=500, gt=0)
    max_issues_prs: int = Field(default=300, gt=0)

    # Abuse throttling and requests (API §9.2, §12)
    rate_limit_auth_per_min: int = Field(default=20, gt=0)
    rate_limit_expensive_per_min: int = Field(default=10, gt=0)
    rate_limit_general_per_min: int = Field(default=120, gt=0)
    max_request_body_kb: int = Field(default=64, gt=0)
    stream_keepalive_seconds: int = Field(default=15, gt=0)
    stream_max_seconds: int = Field(default=120, gt=0)

    # Sessions and thread memory
    session_lifetime_hours: int = Field(default=168, gt=0)
    session_idle_hours: int = Field(default=24, gt=0)
    anon_session_hours: int = Field(default=24, gt=0)
    max_thread_context_messages: int = Field(default=10, gt=0)

    # Retrieval and chunking
    retr_top_k_vector: int = Field(default=20, gt=0)
    retr_top_k_keyword: int = Field(default=20, gt=0)
    retr_context_token_budget: int = Field(default=6000, gt=0)
    chunk_max_tokens: int = Field(default=DEFAULT_CHUNK_MAX_TOKENS, gt=0)
    cpp_extensions: str = ".h,.hpp,.cpp,.cc,.cxx"

    # Worker
    run_worker_in_process: bool = False
    worker_poll_seconds: float = Field(default=5.0, gt=0)
    cleanup_interval_hours: int = Field(default=6, ge=0)
    worker_concurrency: int = Field(default=1, gt=0)
    job_lease_seconds: int = Field(default=300, gt=0)

    @field_validator("app_base_url")
    @classmethod
    def validate_app_base_url(cls, value: str) -> str:
        stripped = value.strip().rstrip("/")
        if not (stripped.startswith("http://") or stripped.startswith("https://")):
            raise ValueError("APP_BASE_URL must start with http:// or https://")
        return stripped

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped.startswith("postgresql"):
            raise ValueError("DATABASE_URL must be a PostgreSQL connection URL")
        return stripped

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in _VALID_LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(_VALID_LOG_LEVELS)}")
        return normalized

    @field_validator("chunk_max_tokens")
    @classmethod
    def validate_chunk_max_tokens(cls, value: int) -> int:
        if value >= EMBEDDING_INPUT_TOKEN_LIMIT:
            raise ValueError(
                f"CHUNK_MAX_TOKENS must stay below embedding limit ({EMBEDDING_INPUT_TOKEN_LIMIT})"
            )
        return value

    @model_validator(mode="after")
    def validate_environment_rules(self) -> "Settings":
        if self.enable_api_docs is None:
            self.enable_api_docs = self.app_env == AppEnv.DEV

        if self.app_env == AppEnv.PROD:
            if self.enable_api_docs:
                raise ValueError("ENABLE_API_DOCS must be false in prod")
            required_prod_fields = (
                "session_secret",
                "token_encryption_key",
                "ip_hash_salt",
                "github_oauth_client_id",
                "github_oauth_client_secret",
                "github_oauth_redirect_url",
                "llm_api_key",
                "embedding_api_key",
            )
            missing = [
                field_name.upper()
                for field_name in required_prod_fields
                if not getattr(self, field_name)
            ]
            if missing:
                raise ValueError(f"Missing required production variables: {', '.join(missing)}")

        return self

    @property
    def cpp_extension_tuple(self) -> tuple[str, ...]:
        """Return normalized C++ file extensions configured for chunking."""
        return tuple(ext.strip().lower() for ext in self.cpp_extensions.split(",") if ext.strip())


def resolve_default_env_file() -> Path | None:
    """Locate .env in the current directory or repository root, if present."""
    cwd_env = Path(".env")
    if cwd_env.is_file():
        return cwd_env
    repo_root_env = Path(__file__).resolve().parents[3] / ".env"
    if repo_root_env.is_file():
        return repo_root_env
    return None


def parse_env_file(path: Path) -> dict[str, str]:
    """Read non-empty KEY=VALUE pairs from a dotenv file without mutating os.environ."""
    parsed: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cleaned_key = key.strip()
        cleaned_value = value.strip().strip("'\"")
        if cleaned_key and cleaned_value:
            parsed[cleaned_key] = cleaned_value
    return parsed


def load_settings(
    env: Mapping[str, str] | None = None,
    env_file: Path | None = None,
) -> Settings:
    """Load and validate application settings from environment variables.

    Raises ConfigError if required variables are missing or invalid.
    """
    raw_env: dict[str, Any] = {}
    if env is None:
        resolved_env_file = env_file if env_file is not None else resolve_default_env_file()
        if resolved_env_file is not None and resolved_env_file.is_file():
            raw_env.update(parse_env_file(resolved_env_file))

    source = env if env is not None else os.environ
    for key, value in source.items():
        if value != "":
            raw_env[key] = value

    normalized = {key.lower(): value for key, value in raw_env.items()}
    try:
        return Settings.model_validate(normalized)
    except ValidationError as exc:
        # Surface field names and validation reasons without echoing secret values.
        details = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']).upper()}: {err['msg']}"
            for err in exc.errors()
        )
        raise ConfigError(f"Invalid configuration: {details}") from exc
