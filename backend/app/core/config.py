from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

#path to .env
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

    DATABASE_URL: str = (
        "postgresql+asyncpg://docusearch:docusearch_dev_password@localhost:5432/docusearch"
    )

    REDIS_URL: str = "redis://localhost:6379/0"

    # S3-compatible object storage (MinIO locally, R2/B2/S3 in prod)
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

    # Embeddings (100% free local ONNX via fastembed, or deterministic local-hash for tests)
    EMBEDDING_PROVIDER: str = "fastembed"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIM: int = 384
    EMBEDDING_BATCH_SIZE: int = 32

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


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance so .env is parsed once."""
    return Settings()
