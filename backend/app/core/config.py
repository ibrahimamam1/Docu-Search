from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Look for .env in the repository root (one level above backend/)
ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Typed application configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "DocuSearch Workspace"
    ENVIRONMENT: str = "development"
    DEBUG: bool = True
    API_V1_PREFIX: str = "/api/v1"

    # PostgreSQL + pgvector (asyncpg driver)
    DATABASE_URL: str = (
        "postgresql+asyncpg://docusearch:docusearch_dev_password@localhost:5432/docusearch"
    )

    # Redis (task queue, pub/sub, rate limiting)
    REDIS_URL: str = "redis://localhost:6379/0"

    # S3-compatible object storage (MinIO locally, Backblaze B2 / R2 / S3 in prod)
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_PUBLIC_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "docusearch-files"
    S3_REGION: str = "us-east-1"
    MAX_UPLOAD_SIZE_BYTES: int = 50 * 1024 * 1024  # 50 MB
    PRESIGNED_PUT_TTL_SECONDS: int = 300  # 5 minutes
    PRESIGNED_GET_TTL_SECONDS: int = 900  # 15 minutes

    # Auth
    JWT_SECRET_KEY: str = "dev-only-change-me-in-production-32bytes-minimum"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # CORS
    FRONTEND_ORIGIN: str = "http://localhost:5173"

    # Embeddings (fastembed | gemini | huggingface | local-hash)
    EMBEDDING_PROVIDER: str = "fastembed"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIM: int = 384
    EMBEDDING_BATCH_SIZE: int = 32
    HF_TOKEN: str = ""

    # LLM Providers (100% free options: auto, extractive, ollama, groq, gemini)
    LLM_PROVIDER: str = "auto"
    OLLAMA_BASE_URL: str = ""
    OLLAMA_MODEL: str = "llama3.2:3b"
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "llama-3.1-8b-instant"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.0-flash"

    # Rate Limiting (requests per 60s window)
    RATE_LIMIT_CHAT_PER_MIN: int = 30
    RATE_LIMIT_UPLOAD_PER_MIN: int = 20

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        """Accept standard Neon/Postgres DSNs and convert them cleanly for asyncpg."""
        if not isinstance(value, str):
            return value
        if value.startswith("postgres://"):
            value = "postgresql+asyncpg://" + value[len("postgres://") :]
        elif value.startswith("postgresql://"):
            value = "postgresql+asyncpg://" + value[len("postgresql://") :]

        parsed = urlparse(value)
        if not parsed.query:
            return value

        params = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if "sslmode" in params:
            sslmode = params.pop("sslmode")
            if sslmode in {"require", "verify-ca", "verify-full"} and "ssl" not in params:
                params["ssl"] = "require"
        params.pop("channel_binding", None)
        return urlunparse(parsed._replace(query=urlencode(params)))

    @field_validator("FRONTEND_ORIGIN", mode="before")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/") if isinstance(value, str) else value

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip().rstrip("/")
            for origin in self.FRONTEND_ORIGIN.split(",")
            if origin.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance so .env is parsed once."""
    return Settings()
