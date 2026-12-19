"""Application configuration loaded from environment variables and .env."""

from functools import lru_cache
import os
from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the Tiffinly support chatbot.

    Reads values from OS environment variables first, then falls back to `.env` if present.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: str = "gemini"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_fallback_model: str = "gemini-3.1-flash-lite"

    @model_validator(mode="after")
    def _fallback_google_api_key(self) -> "Settings":
        if not self.gemini_api_key.strip():
            self.gemini_api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
        return self
    fallback_provider: str = "ollama"
    ollama_model: str = "llama3.2:3b"
    ollama_host: str = "http://localhost:11434"

    embed_model: str = "BAAI/bge-small-en-v1.5"
    similarity_threshold: float = 0.57
    off_topic_threshold: float = 0.54
    top_k: int = 5
    merge_classify_and_answer: bool = True

    chroma_path: Path = Path("./chroma_db")
    chroma_collection: str = "tiffinly_help"
    db_path: Path = Path("./chats.db")
    cache_dir: Path = Path("./.cache")
    articles_dir: Path = Path("./data/articles")

    rate_limit_per_minute: int = 20
    max_input_chars: int = 1000
    handoff_response_hours: int = 2

    # Admin dashboard 6-digit numeric passcode and session signing settings
    admin_pin: str = "246810"
    showcase_show_pin: bool = True
    admin_session_secret: str = ""
    admin_session_ttl_seconds: int = 14400
    admin_max_login_attempts: int = 5
    admin_lockout_seconds: int = 60

    # Fictional company contact info allow-listed from PII redaction
    support_email: str = "support@tiffinly.example"
    support_phone: str = "+91-80-4000-0100"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
