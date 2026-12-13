"""Local Ollama HTTP inference client (runs exclusively on the base computer)."""
from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from ai.config import AISettings

logger = logging.getLogger("hw2.ai.ollama")


def ollama_base_url_candidates(base_url: str) -> list[str]:
    """Return the configured Ollama URL and a native-host fallback for Docker URLs."""
    configured = base_url.rstrip("/")
    candidates = [configured]
    native_host = re.sub(r"//host\.docker\.internal(?=[:/]|$)", "//127.0.0.1", configured, count=1)
    if native_host != configured:
        candidates.append(native_host)
    return candidates


class OllamaUnavailableError(RuntimeError):
    """Raised when local Ollama daemon is unreachable or model is missing."""


class OllamaClient:
    def __init__(self, settings: AISettings) -> None:
        self.base_urls = ollama_base_url_candidates(settings.OLLAMA_URL)
        self.base_url = self.base_urls[0]
        self.model = settings.OLLAMA_MODEL
        self.timeout_s = settings.OLLAMA_TIMEOUT_S
        self.num_ctx = settings.OLLAMA_NUM_CTX
        self.keep_alive = settings.OLLAMA_KEEP_ALIVE

    def health(self) -> str:
        for base_url in self.base_urls:
            try:
                r = httpx.get(f"{base_url}/api/tags", timeout=1.5, trust_env=False)
                if r.status_code == 200:
                    self.base_url = base_url
                    return "ok"
            except Exception:
                continue
        return "unavailable"

    def available_models(self) -> list[str]:
        for base_url in self.base_urls:
            try:
                r = httpx.get(f"{base_url}/api/tags", timeout=2.0, trust_env=False)
                r.raise_for_status()
                models = [str(m.get("name", "")) for m in r.json().get("models", []) if m.get("name")]
                if models:
                    self.base_url = base_url
                    return models
            except Exception as exc:
                logger.debug("Ollama model listing failed at %s: %s", base_url, exc)
        return []

    def generate(
        self,
        prompt: str,
        system_prompt: str,
        max_tokens: int = 240,
        temperature: float = 0.1,
    ) -> tuple[str, str]:
        """Generate a grounded response from local Ollama; returns ``(response_text, model_used)``."""
        target_model = self.model
        models = self.available_models()
        if not models:
            raise OllamaUnavailableError(
                f"Ollama is unavailable at {', '.join(self.base_urls)} or has no models installed."
            )

        if target_model not in models:
            # Allow tag-suffixed variants while never silently switching to an unrelated model.
            prefix_match = next((m for m in models if m.startswith(target_model)), None)
            if prefix_match is None:
                raise OllamaUnavailableError(
                    f"Configured Ollama model '{target_model}' is not installed. "
                    f"Available models: {', '.join(models)}."
                )
            target_model = prefix_match

        payload: dict[str, Any] = {
            "model": target_model,
            "system": system_prompt,
            "prompt": prompt,
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": temperature,
                "num_ctx": self.num_ctx,
                "num_predict": max_tokens,
            },
        }
        # Disable extended chain-of-thought thinking if running a qwen3/thinking variant for low latency
        if "qwen3" in target_model.lower():
            payload["think"] = False

        try:
            resp = httpx.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=self.timeout_s,
                trust_env=False,
            )
            resp.raise_for_status()
            data = resp.json()
            text = str(data.get("response") or "").strip()
            if not text:
                raise OllamaUnavailableError("Ollama returned an empty response.")
            return text, target_model
        except OllamaUnavailableError:
            raise
        except Exception as exc:
            raise OllamaUnavailableError(f"Ollama generation failed: {exc}") from exc
