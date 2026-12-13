"""Configurable embedding providers (offline deterministic hashing, Sentence-Transformers, Ollama)."""
from __future__ import annotations

import hashlib
import math
import re
import threading
from typing import Protocol, Sequence

import httpx
import numpy as np

from ai.config import AISettings
from ai.ollama.client import ollama_base_url_candidates

TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_\-]{1,30}")
STOPWORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
        "have", "has", "had", "not", "but", "what", "how", "why", "who", "when",
        "where", "which", "into", "onto", "than", "then", "also", "can", "may",
        "will", "would", "could", "should", "their", "there", "these", "those",
        "about", "over", "under", "between", "during", "after", "before", "such",
    }
)


class Embedder(Protocol):
    @property
    def provider_id(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def _stem_lite(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) > 4 and tok.endswith("ed"):
        return tok[:-2]
    if len(tok) > 4 and tok.endswith("es"):
        return tok[:-2]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


class HashingEmbedder:
    """Offline, zero-download deterministic feature-hashing embedder (unigrams + bigrams, sublinear TF, L2 norm)."""

    def __init__(self, dim: int = 768) -> None:
        self._dim = dim

    @property
    def provider_id(self) -> str:
        return f"hashing:v1:{self._dim}"

    @property
    def dimension(self) -> int:
        return self._dim

    def _encode_one(self, text: str) -> list[float]:
        raw_tokens = TOKEN_RE.findall(text.lower())
        tokens = [_stem_lite(t) for t in raw_tokens if t not in STOPWORDS]
        if not tokens:
            tokens = raw_tokens or ["empty"]

        counts: dict[tuple[int, float], int] = {}
        features: list[tuple[str, float]] = [(t, 1.0) for t in tokens]
        for i in range(len(tokens) - 1):
            features.append((f"{tokens[i]}_{tokens[i + 1]}", 0.7))

        tf: dict[str, tuple[int, float]] = {}
        for feat, weight in features:
            prev_c, _ = tf.get(feat, (0, weight))
            tf[feat] = (prev_c + 1, weight)

        vec = np.zeros(self._dim, dtype=np.float32)
        for feat, (c, weight) in tf.items():
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            h = int.from_bytes(digest, "little")
            idx = h % self._dim
            sign = 1.0 if ((h >> 63) & 1) == 0 else -1.0
            sublinear_tf = (1.0 + math.log(c)) * weight
            vec[idx] += sign * sublinear_tf

        norm = float(np.linalg.norm(vec))
        if norm > 1e-8:
            vec /= norm
        return vec.tolist()

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._encode_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._encode_one(text)


class SentenceTransformerEmbedder:
    _cache_lock = threading.Lock()
    _models: dict[str, object] = {}

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        from sentence_transformers import SentenceTransformer

        self._model_name = model_name or "all-MiniLM-L6-v2"
        with self._cache_lock:
            if self._model_name not in self._models:
                self._models[self._model_name] = SentenceTransformer(self._model_name)
            self._model = self._models[self._model_name]
        self._dim = int(self._model.get_sentence_embedding_dimension())  # type: ignore[attr-defined]

    @property
    def provider_id(self) -> str:
        return f"sentence-transformers:{self._model_name}:{self._dim}"

    @property
    def dimension(self) -> int:
        return self._dim

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        arr = self._model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)  # type: ignore[attr-defined]
        return np.asarray(arr, dtype=np.float32).tolist()

    def embed_query(self, text: str) -> list[float]:
        return self.embed_texts([text])[0]


class OllamaEmbedder:
    _KNOWN_DIMENSIONS = {"nomic-embed-text": 768}

    def __init__(self, base_url: str, model_name: str = "nomic-embed-text", timeout_s: float = 30.0, keep_alive: str = "30m") -> None:
        self._base_urls = ollama_base_url_candidates(base_url)
        self._base_url = self._base_urls[0]
        self._model_name = model_name or "nomic-embed-text"
        self._timeout_s = timeout_s
        self._keep_alive = keep_alive
        known_dim = self._KNOWN_DIMENSIONS.get(self._model_name.split(":", 1)[0].lower())
        if known_dim is None:
            probe = self._embed_batch(["dimension probe"])
            self._dim = len(probe[0])
        else:
            self._dim = known_dim

    @property
    def provider_id(self) -> str:
        return f"ollama:{self._model_name}:{self._dim}"

    @property
    def dimension(self) -> int:
        return self._dim

    def _embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        last_error: Exception | None = None
        for base_url in self._base_urls:
            try:
                resp = httpx.post(
                    f"{base_url}/api/embed",
                    json={"model": self._model_name, "input": list(texts), "keep_alive": self._keep_alive},
                    timeout=self._timeout_s,
                    trust_env=False,
                )
                resp.raise_for_status()
                embeddings = resp.json()["embeddings"]
                self._base_url = base_url
                out: list[list[float]] = []
                for row in embeddings:
                    v = np.asarray(row, dtype=np.float32)
                    n = float(np.linalg.norm(v))
                    if n > 1e-8:
                        v /= n
                    out.append(v.tolist())
                return out
            except (httpx.HTTPError, KeyError, TypeError) as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise RuntimeError("No Ollama embedding endpoint is configured.")

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed_batch(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._embed_batch([text])[0]


def get_embedder(settings: AISettings) -> Embedder:
    prov = settings.EMBEDDING_PROVIDER
    if prov == "hashing":
        return HashingEmbedder(dim=settings.HASHING_DIM)
    if prov == "sentence-transformers":
        return SentenceTransformerEmbedder(model_name=settings.EMBEDDING_MODEL or "all-MiniLM-L6-v2")
    if prov == "ollama":
        return OllamaEmbedder(
            base_url=settings.OLLAMA_URL,
            model_name=settings.EMBEDDING_MODEL or "nomic-embed-text",
            timeout_s=settings.OLLAMA_TIMEOUT_S,
            keep_alive=settings.OLLAMA_KEEP_ALIVE,
        )
    raise ValueError(f"Unsupported EMBEDDING_PROVIDER: {prov}")
