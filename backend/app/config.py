"""Application settings, loaded from environment variables and config/.env."""

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# Rule 2: only the local sandbox is reachable. "db" is the Compose service name.
ALLOWED_DB_HOSTS = frozenset({"localhost", "127.0.0.1", "db"})

# libpq treats a dbname containing "=" or a URI as a full connection string, which could
# override the host. Plain identifiers only.
_IDENTIFIER = r"^[A-Za-z_][A-Za-z0-9_]*$"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / "config" / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        # Keep rejected values (possibly secrets) out of validation error messages
        hide_input_in_errors=True,
    )

    # Keys are optional until the phase that uses them
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = "claude-opus-5-5"
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")
    # LANGFUSE_HOST is the older name (used by the project spec) and is still accepted.
    # LANGFUSE_BASE_URL wins if both are set.
    langfuse_base_url: str = Field(
        "https://cloud.langfuse.com",
        validation_alias=AliasChoices("langfuse_base_url", "langfuse_host"),
    )
    teams_webhook_url: SecretStr = SecretStr("")

    sandbox_db_host: str = "127.0.0.1"
    sandbox_db_port: int = Field(5432, ge=1, le=65535)
    sandbox_db_name: str = Field("scriptsmith_sandbox", pattern=_IDENTIFIER)
    sandbox_db_user: str = Field("scriptsmith_sandbox", pattern=_IDENTIFIER)
    sandbox_db_password: SecretStr = SecretStr("")

    # Calls to Claude. The SDK retries rate limits, overload and server errors with backoff.
    llm_timeout_seconds: float = Field(60.0, gt=0, le=600)
    llm_max_retries: int = Field(4, ge=0, le=10)
    llm_max_output_tokens: int = Field(4096, ge=256, le=16384)

    confidence_threshold: float = Field(0.80, ge=0.0, le=1.0)
    app_db_path: Path = Path("data/app.sqlite")
    runs_dir: Path = Path("data/runs")

    @field_validator("sandbox_db_host")
    @classmethod
    def _local_host_only(cls, host: str) -> str:
        if host not in ALLOWED_DB_HOSTS:
            allowed = ", ".join(sorted(ALLOWED_DB_HOSTS))
            raise ValueError(f"SANDBOX_DB_HOST must be one of: {allowed}")
        # The port is published on IPv4 only. On Windows "localhost" tries IPv6 first and
        # each connection stalls for about 5 seconds before falling back.
        return "127.0.0.1" if host == "localhost" else host

    @field_validator("app_db_path", "runs_dir")
    @classmethod
    def _resolve_from_repo_root(cls, path: Path) -> Path:
        # An absolute path is kept as is
        return REPO_ROOT / path


@lru_cache
def get_settings() -> Settings:
    return Settings()
