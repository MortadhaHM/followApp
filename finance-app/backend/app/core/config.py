"""
Application configuration loaded from environment variables (.env file).
Centralizes database URL, JWT settings, and token expiration.
"""

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Always load .env from the backend folder, regardless of where the command is run from
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    """Reads config from .env so secrets are not hard-coded in source files."""

    DATABASE_URL: str
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 10080  # 7 days

    # --- AI assistant ("Ask MorTrack") ---
    # Any OpenAI-compatible endpoint works. Defaults target Google Gemini's free tier.
    # Leave LLM_API_KEY empty to disable the AI endpoints (they return 503).
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    LLM_MODEL: str = "gemini-3.5-flash-lite"
    EMBEDDING_MODEL: str = "gemini-embedding-001"
    # Must match the vector(N) column created in migration 003.
    EMBEDDING_DIM: int = 768
    AI_MAX_TOOL_STEPS: int = 5

    @field_validator("DATABASE_URL")
    @classmethod
    def use_psycopg2_driver(cls, url: str) -> str:
        """
        SQLAlchemy 2.1+ maps a bare "postgresql://" URL to psycopg 3, which is not
        installed. Pin the psycopg2 driver so a fresh deploy can't break on upgrade.
        """
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg2://" + url[len(prefix):]
        return url

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
    )


# Single shared settings instance used across the app
settings = Settings()
