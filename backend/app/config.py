"""Application configuration loaded from environment variables / .env.

Never hardcodes secrets. In ``HW2_ENV=production``, startup refuses if
``JWT_SECRET`` is missing or shorter than 32 characters, or if required
database / MQTT credentials are empty. In ``development`` / ``test``, an
ephemeral secret is generated per process with a warning log.
"""
from __future__ import annotations

import logging
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote_plus

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("hw2.config")


class Settings(BaseSettings):
    """HW-2 backend runtime settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # General
    HW2_ENV: Literal["development", "production", "test"] = "development"
    HW2_DATA_DIR: str = "./data"
    TZ_OFFSET_MIN: int = 330

    # Database
    DATABASE_URL: str = ""
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: str = "hw2"
    POSTGRES_PASSWORD: str = ""
    POSTGRES_DB: str = "hw2"

    # Auth & Security
    JWT_SECRET: str = ""
    ACCESS_TOKEN_TTL_MIN: int = 15
    REFRESH_TOKEN_TTL_DAYS: int = 7
    CORS_ORIGINS: str = "http://localhost:5173,http://localhost:5174"
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_WINDOW_SECONDS: int = 300
    RECOVERY_TOKEN_TTL_MIN: int = 30

    # Admin bootstrap (used only by scripts/initialize_database.py)
    INITIAL_ADMIN_USERNAME: str = "admin"
    INITIAL_ADMIN_PASSWORD: str = ""

    # MQTT
    MQTT_ENABLED: bool = True
    MQTT_CLIENT_ID: str = "hw2-backend-gateway"
    MQTT_HOST: str = "localhost"
    MQTT_PORT: int = 1883
    MQTT_TLS: bool = False
    MQTT_CA_CERT: str = ""
    MQTT_SERVICE_USERNAME: str = "hw2-backend"
    MQTT_SERVICE_PASSWORD: str = ""
    MOSQUITTO_PASSWD_FILE: str = "./infra/mosquitto/config/passwd"

    # Watchdog & Baseline parameters (configurable engineering defaults)
    DEVICE_OFFLINE_SECONDS: int = 90
    WATCHDOG_INTERVAL_SECONDS: int = 15
    BASELINE_MIN_REST_PROVISIONAL: int = 30
    BASELINE_MIN_REST_ESTABLISHED: int = 120
    BASELINE_MIN_SESSIONS_ESTABLISHED: int = 3
    BASELINE_MIN_DAYS_ESTABLISHED: int = 2

    # AI / RAG / Speech
    OLLAMA_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen2.5:1.5b"
    OLLAMA_TIMEOUT_S: int = 60
    EMBEDDING_PROVIDER: str = "hashing"
    EMBEDDING_MODEL: str = ""
    QDRANT_URL: str = ""
    QDRANT_PATH: str = "./data/qdrant"
    QDRANT_COLLECTION: str = "hw2_knowledge"
    RAG_TOP_K: int = 5
    STT_PROVIDER: str = "faster-whisper"
    STT_MODEL: str = "base.en"
    TTS_PROVIDER: str = "piper"
    PIPER_VOICE: str = "./data/voices/en_US-lessac-medium.onnx"
    AUDIO_CACHE_DIR: str = "./data/audio"

    @model_validator(mode="after")
    def _validate_security_posture(self) -> "Settings":
        if self.HW2_ENV == "production":
            if not self.JWT_SECRET or len(self.JWT_SECRET) < 32:
                raise ValueError(
                    "Refusing to start in HW2_ENV=production: JWT_SECRET must be set and >= 32 characters."
                )
            if not self.DATABASE_URL and not self.POSTGRES_PASSWORD:
                raise ValueError(
                    "Refusing to start in HW2_ENV=production: DATABASE_URL or POSTGRES_PASSWORD must be set."
                )
            if self.MQTT_ENABLED and not self.MQTT_SERVICE_PASSWORD:
                raise ValueError(
                    "Refusing to start in HW2_ENV=production: MQTT_SERVICE_PASSWORD must be set when MQTT_ENABLED=true."
                )
        else:
            if not self.JWT_SECRET or len(self.JWT_SECRET) < 32:
                self.JWT_SECRET = secrets.token_urlsafe(48)
                logger.warning(
                    "JWT_SECRET is unset or <32 chars in %s mode; generated ephemeral process secret.",
                    self.HW2_ENV,
                )
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def effective_database_url(self) -> str:
        if self.DATABASE_URL.strip():
            url = self.DATABASE_URL.strip()
            if url.startswith("sqlite:///") and ":memory:" not in url:
                raw_path = url.replace("sqlite:///", "", 1)
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
            return url
        if self.POSTGRES_PASSWORD:
            pw = quote_plus(self.POSTGRES_PASSWORD)
            user = quote_plus(self.POSTGRES_USER)
            return (
                f"postgresql+psycopg2://{user}:{pw}"
                f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
            )
        # No-Docker development fallback
        data_dir = Path(self.HW2_DATA_DIR)
        data_dir.mkdir(parents=True, exist_ok=True)
        sqlite_path = (data_dir / "hw2.db").resolve().as_posix()
        logger.info("No PostgreSQL credentials configured; using local SQLite database at %s", sqlite_path)
        return f"sqlite:///{sqlite_path}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
