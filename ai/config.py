"""Configuration for the HW-2 Local AI, RAG, Qdrant, and Speech subsystem."""
from __future__ import annotations

from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict


class AISettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    HW2_DATA_DIR: str = "./data"

    # Local Ollama
    OLLAMA_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen2.5:1.5b"
    OLLAMA_TIMEOUT_S: float = 60.0
    OLLAMA_NUM_CTX: int = 3072
    OLLAMA_KEEP_ALIVE: str = "15m"

    # Embeddings
    EMBEDDING_PROVIDER: Literal["hashing", "sentence-transformers", "ollama"] = "hashing"
    EMBEDDING_MODEL: str = ""
    HASHING_DIM: int = 768

    # Qdrant Vector Store (empty QDRANT_URL -> embedded local filesystem mode at QDRANT_PATH)
    QDRANT_URL: str = ""
    QDRANT_PATH: str = "./data/qdrant"
    QDRANT_COLLECTION: str = "hw2_knowledge"
    RAG_TOP_K: int = 5
    RAG_MIN_SCORE: float = 0.12  # Minimum hybrid relevance score after vector/keyword reranking

    # Local Speech (optional packages; zero cloud traffic)
    STT_PROVIDER: Literal["faster-whisper", "none"] = "faster-whisper"
    STT_MODEL: str = "base.en"
    TTS_PROVIDER: Literal["piper", "none"] = "piper"
    PIPER_VOICE: str = "./data/voices/en_US-lessac-medium.onnx"
    AUDIO_CACHE_DIR: str = "./data/audio"
