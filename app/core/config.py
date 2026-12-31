"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings with safe local defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # App
    app_name: str = "ProcureAI"
    app_version: str = "0.1.0"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_debug: bool = True
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"

    # Database
    database_url: str = (
        "postgresql+asyncpg://procureai:procureai_dev_password@localhost:5432/procureai"
    )
    db_echo: bool = False

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        """Ensure managed Postgres URLs (e.g. Neon) work with SQLAlchemy + asyncpg."""
        if not isinstance(value, str):
            return value
        if value.startswith("postgres://"):
            value = "postgresql+asyncpg://" + value.removeprefix("postgres://")
        elif value.startswith("postgresql://"):
            value = "postgresql+asyncpg://" + value.removeprefix("postgresql://")

        if value.startswith("postgresql+asyncpg://") and "?" in value:
            parts = urlsplit(value)
            query_items: list[tuple[str, str]] = []
            for key, val in parse_qsl(parts.query, keep_blank_values=True):
                if key == "sslmode":
                    query_items.append(("ssl", val))
                elif key == "channel_binding":
                    # Not supported by asyncpg
                    continue
                else:
                    query_items.append((key, val))
            value = urlunsplit(parts._replace(query=urlencode(query_items)))
        return value

    # Storage
    storage_backend: Literal["local"] = "local"
    storage_dir: Path = Path("data/uploads")
    max_upload_size_mb: int = Field(default=10, ge=1, le=100)
    allowed_upload_extensions: tuple[str, ...] = (".pdf", ".xlsx", ".docx")

    # External LLM (used starting Day 2 extraction and Day 3+ agents)
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    gemini_max_retries: int = Field(default=2, ge=0, le=5)

    # RAG / Vector store (Day 2)
    chroma_dir: Path = Path("data/chroma")
    policies_dir: Path = Path("data/procurement_policies")
    embedding_model: str = "all-MiniLM-L6-v2"

    # LangGraph checkpointing (Day 3)
    checkpoint_database_url: str | None = None
    enable_postgres_checkpointer: bool = True

    # Auth & RBAC (Day 5)
    jwt_secret_key: str = "dev-only-insecure-secret-change-in-production-32chars"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=60, ge=5, le=1440)
    seed_demo_users: bool = True
    demo_analyst_password: str = "AnalystDemo123!"
    demo_manager_password: str = "ManagerDemo123!"
    demo_admin_password: str = "AdminDemo123!"

    # Reliability, timeouts & retries (Day 5)
    tool_timeout_seconds: float = Field(default=30.0, ge=0.01, le=300.0)
    extraction_tool_timeout_seconds: float = Field(default=90.0, ge=0.01, le=600.0)
    node_timeout_seconds: float = Field(default=120.0, ge=0.01, le=600.0)
    transient_max_retries: int = Field(default=2, ge=0, le=5)
    retry_base_backoff_seconds: float = Field(default=0.5, ge=0.0, le=30.0)
    retry_max_backoff_seconds: float = Field(default=8.0, ge=0.0, le=60.0)

    # CORS (Day 5, ready for Day 6 Streamlit/frontend)
    cors_allowed_origins: tuple[str, ...] = (
        "http://localhost:8501",
        "http://127.0.0.1:8501",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    )

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def is_default_jwt_secret(self) -> bool:
        return self.jwt_secret_key.startswith("dev-only-insecure-secret") or (
            self.jwt_secret_key.startswith("your_")
        )

    def validate_runtime_security(self) -> None:
        """Fail fast in staging/production when using an insecure default JWT secret."""
        if self.app_env in {"staging", "production"} and (
            self.is_default_jwt_secret or len(self.jwt_secret_key) < 32
        ):
            raise RuntimeError(
                "JWT_SECRET_KEY must be set to a strong random secret (>= 32 chars) "
                f"when APP_ENV={self.app_env}."
            )

    @property
    def psycopg_checkpoint_url(self) -> str | None:
        """Return a psycopg v3 compatible DSN for AsyncPostgresSaver, or None for SQLite."""
        raw = self.checkpoint_database_url or self.database_url
        if raw.startswith("sqlite"):
            return None
        if raw.startswith("postgres://"):
            raw = "postgresql://" + raw.removeprefix("postgres://")
        elif raw.startswith("postgresql+asyncpg://"):
            raw = "postgresql://" + raw.removeprefix("postgresql+asyncpg://")
        elif raw.startswith("postgresql+psycopg://"):
            raw = "postgresql://" + raw.removeprefix("postgresql+psycopg://")

        if raw.startswith("postgresql://") and "ssl=" in raw and "sslmode=" not in raw:
            parts = urlsplit(raw)
            query_items = [
                ("sslmode", val) if key == "ssl" else (key, val)
                for key, val in parse_qsl(parts.query, keep_blank_values=True)
            ]
            raw = urlunsplit(parts._replace(query=urlencode(query_items)))
        return raw


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
