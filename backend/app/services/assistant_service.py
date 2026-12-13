"""Assistant service bridging FastAPI/MQTT with ``ai.orchestrator`` and speech modules.

Uses lazy imports for ``ai.orchestrator.Assistant``, ``ai.config.AISettings``,
and ``ai.speech.{stt,tts}``. If Wave 2's ``ai.orchestrator`` is not yet present,
personal sensor, baseline, reminder, and device-status queries are answered
deterministically from ``SQLAssistantDataProvider`` without fabricating numbers,
while literature/RAG queries return HTTP 503 ``ai_orchestrator_unavailable``.
"""
from __future__ import annotations

import io
import logging
import secrets
import threading
import time
import wave
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import status
from sqlalchemy.orm import Session

from ai.interfaces import AssistantAnswer, DataFact, SourceRef
from backend.app.config import get_settings
from backend.app.exceptions import AppError
from backend.app.models.entities import AIConversation, iso_utc, utcnow
from backend.app.services.assistant_provider import SQLAssistantDataProvider

logger = logging.getLogger("hw2.assistant")

_AI_HEALTH_LOCK = threading.Lock()
_AI_HEALTH_STATE: dict[str, str] = {"ollama": "checking", "vector_db": "checking"}
_AI_HEALTH_CHECKED_AT = 0.0
_AI_HEALTH_IN_FLIGHT = False


@lru_cache(maxsize=1)
def _get_local_assistant() -> Any:
    """Reuse the RAG embedder/vector store instead of probing Ollama per request."""
    from ai.config import AISettings  # type: ignore[import-not-found]
    from ai.orchestrator import Assistant  # type: ignore[import-not-found]

    return Assistant(AISettings())

DISCLAIMER_TEXT = (
    "Research prototype — not a medical device. Sensor values are labelled with their "
    "quality; research information is cited and is not a diagnosis."
)


def _serialize_data_fact(f: DataFact) -> dict[str, Any]:
    return {
        "label": f.label,
        "value": f.value,
        "unit": f.unit,
        "quality": f.quality,
        "measured_at": iso_utc(f.measured_at),
        "source": f.source,
        "note": f.note,
    }


def _serialize_source_ref(s: SourceRef) -> dict[str, Any]:
    return {
        "n": s.n,
        "title": s.title,
        "authors": s.authors,
        "year": s.year,
        "doi": s.doi,
        "url": s.url,
        "page": s.page,
        "verification_status": s.verification_status,
        "relevance_score": s.relevance_score,
    }


def _fallback_answer(
    question: str,
    astronaut_id: str | None,
    provider: SQLAssistantDataProvider,
) -> AssistantAnswer:
    """Deterministic data-grounded fallback when ``ai.orchestrator`` is not installed yet."""
    q_low = question.lower()
    t0 = time.perf_counter()

    vitals_keywords = (
        "heart rate", "hr", "pulse", "bpm", "spo2", "oxygen", "saturation",
        "temp", "temperature", "vital", "reading", "how am i", "my status",
    )
    reminder_keywords = ("reminder", "schedule", "due", "task", "medication", "hydrate", "hydration")
    baseline_keywords = ("baseline", "normal range", "resting")
    sensor_keywords = ("sensor", "battery", "device", "watch", "contact", "signal", "quality")

    if any(k in q_low for k in reminder_keywords):
        if not astronaut_id:
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                "astronaut_id is required for personal reminder queries.",
                code="missing_astronaut_id",
            )
        rems = provider.reminders(astronaut_id)
        facts = [
            DataFact(
                label=f"Reminder ({r.category})",
                value=r.title,
                quality="GOOD",
                measured_at=r.due_at,
                source="reminder",
                note=f"status={r.status}",
            )
            for r in rems
        ]
        if not rems:
            text = "You have no pending scheduled, due, or snoozed reminders."
        else:
            items = ", ".join(f"{r.title} ({r.status} at {iso_utc(r.due_at)})" for r in rems[:5])
            text = f"You have {len(rems)} active reminder(s): {items}."
        return AssistantAnswer(
            answer=text,
            intent="reminders",
            data_facts=facts,
            sources=[],
            model=None,
            used_llm=False,
            latency_ms={"total": round((time.perf_counter() - t0) * 1000, 2), "retrieval": 0.0, "llm": 0.0},
            disclaimer=DISCLAIMER_TEXT,
        )

    if any(k in q_low for k in baseline_keywords):
        if not astronaut_id:
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                "astronaut_id is required for personal baseline queries.",
                code="missing_astronaut_id",
            )
        facts = list(provider.baseline_facts(astronaut_id))
        parts = [
            f"{f.label}: {f.value} {f.unit}".strip() + (f" ({f.note})" if f.note else "")
            for f in facts
        ]
        return AssistantAnswer(
            answer="; ".join(parts) if parts else "No personal baseline data is available yet.",
            intent="personal_baseline",
            data_facts=facts,
            sources=[],
            model=None,
            used_llm=False,
            latency_ms={"total": round((time.perf_counter() - t0) * 1000, 2), "retrieval": 0.0, "llm": 0.0},
            disclaimer=DISCLAIMER_TEXT,
        )

    if any(k in q_low for k in sensor_keywords):
        if not astronaut_id:
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                "astronaut_id is required for device status queries.",
                code="missing_astronaut_id",
            )
        statuses = provider.sensor_status(astronaut_id)
        facts = [
            DataFact(
                label=s.metric_or_sensor,
                value=s.health,
                quality=s.health if s.health in ("GOOD", "OK") else "N/A",
                measured_at=s.since,
                source="device",
                note=s.detail,
            )
            for s in statuses
        ]
        summary = "; ".join(f"{s.metric_or_sensor}: {s.detail}" for s in statuses[:6])
        return AssistantAnswer(
            answer=summary,
            intent="sensor_status",
            data_facts=facts,
            sources=[],
            model=None,
            used_llm=False,
            latency_ms={"total": round((time.perf_counter() - t0) * 1000, 2), "retrieval": 0.0, "llm": 0.0},
            disclaimer=DISCLAIMER_TEXT,
        )

    if any(k in q_low for k in vitals_keywords):
        if not astronaut_id:
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                "astronaut_id is required for personal vitals queries.",
                code="missing_astronaut_id",
            )
        facts = list(provider.latest_vitals(astronaut_id))
        if len(facts) == 1 and facts[0].value is None and facts[0].quality == "N/A":
            text = "No sensor telemetry has been recorded for this astronaut yet."
        else:
            lines: list[str] = []
            for f in facts:
                if f.value is None:
                    lines.append(f"{f.label}: unavailable (quality={f.quality})")
                else:
                    unit_part = f" {f.unit}" if f.unit else ""
                    note_part = f" [{f.note}]" if f.note else ""
                    lines.append(f"{f.label}: {f.value}{unit_part} (quality={f.quality}){note_part}")
            if "trend" in q_low or "hour" in q_low:
                now = utcnow()
                summary = provider.series_summary(astronaut_id, "hr", now - timedelta(hours=1), now)
                if summary.n_good > 0:
                    lines.append(
                        f"1h HR summary ({summary.n_good}/{summary.n_total} GOOD): "
                        f"median {summary.median} bpm, range {summary.minimum}-{summary.maximum} bpm"
                    )
            text = ". ".join(lines) + "."
        return AssistantAnswer(
            answer=text,
            intent="current_vitals",
            data_facts=facts,
            sources=[],
            model=None,
            used_llm=False,
            latency_ms={"total": round((time.perf_counter() - t0) * 1000, 2), "retrieval": 0.0, "llm": 0.0},
            disclaimer=DISCLAIMER_TEXT,
        )

    raise AppError(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        "Local AI RAG orchestrator (ai.orchestrator) is not online yet; only personal telemetry, baseline, reminder, and device queries are available in direct fallback mode.",
        code="ai_orchestrator_unavailable",
    )


def ask_assistant(
    db: Session,
    question: str,
    astronaut_id: str | None = None,
    asked_by_user_id: int | None = None,
    channel: str = "app",
    speak: bool = False,
    request_id: str | None = None,
    transcript: str | None = None,
) -> dict[str, Any]:
    """Answer a question via ``ai.orchestrator.Assistant`` (or data-provider fallback) and persist log."""
    provider = SQLAssistantDataProvider(db)
    req_id = request_id or f"REQ-APP-{secrets.token_hex(6)}"
    t_start = time.perf_counter()

    ans: AssistantAnswer
    try:
        orchestrator = _get_local_assistant()
        ans = orchestrator.answer(
            question=question,
            astronaut_id=astronaut_id,
            provider=provider,
            channel=channel,
            speak=speak,
        )
    except (ImportError, ModuleNotFoundError):
        ans = _fallback_answer(question=question, astronaut_id=astronaut_id, provider=provider)
        if speak and ans.audio_id is None:
            ans.audio_id = try_synthesize_speech(ans.answer)

    total_ms = round((time.perf_counter() - t_start) * 1000, 2)
    latency = dict(ans.latency_ms or {})
    latency.setdefault("total", total_ms)
    latency.setdefault("retrieval", 0.0)
    latency.setdefault("llm", 0.0)

    serialized_facts = [_serialize_data_fact(f) for f in ans.data_facts]
    serialized_sources = [_serialize_source_ref(s) for s in ans.sources]

    audio_url: str | None = None
    if ans.audio_id:
        fmt_suffix = "?fmt=u8_16k" if channel == "device" else ""
        audio_url = f"/api/v1/assistant/audio/{ans.audio_id}.wav{fmt_suffix}"

    conv = AIConversation(
        request_id=req_id,
        astronaut_id=astronaut_id,
        asked_by_user_id=asked_by_user_id,
        channel=channel,
        question=question,
        transcript=transcript,
        answer=ans.answer,
        intent=ans.intent,
        data_facts_json=serialized_facts,
        sources_json=serialized_sources,
        model=ans.model,
        used_llm=ans.used_llm,
        latency_ms_json=latency,
        audio_id=ans.audio_id,
        created_at=utcnow(),
    )
    db.add(conv)
    db.commit()

    return {
        "request_id": req_id,
        "answer": ans.answer,
        "intent": ans.intent,
        "data_facts": serialized_facts,
        "sources": serialized_sources,
        "model": ans.model,
        "used_llm": ans.used_llm,
        "latency_ms": latency,
        "audio_url": audio_url,
        "disclaimer": ans.disclaimer or DISCLAIMER_TEXT,
    }


def wrap_pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    """Wrap raw 16-bit signed little-endian mono PCM (audio/L16;rate=16000) into RIFF WAV."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def transcribe_voice_bytes(wav_bytes: bytes) -> tuple[str, float]:
    t0 = time.perf_counter()
    try:
        from ai.speech import stt  # type: ignore[import-not-found]

        text = stt.transcribe(wav_bytes)
        return text, round((time.perf_counter() - t0) * 1000, 2)
    except Exception as exc:
        raise AppError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Local speech-to-text is unavailable: {exc}",
            code="stt_unavailable",
        ) from exc


def try_synthesize_speech(text: str) -> str | None:
    try:
        from ai.speech import tts  # type: ignore[import-not-found]

        return tts.synthesize(text)
    except Exception:
        return None


def resolve_tts_audio_path(audio_id: str, fmt: str = "pcm16") -> Path:
    """Locate synthesized WAV via ``ai.speech.tts.audio_path`` or local AUDIO_CACHE_DIR."""
    safe_id = "".join(c for c in audio_id if c.isalnum() or c in ("-", "_"))
    if not safe_id or safe_id != audio_id:
        raise AppError(status.HTTP_400_BAD_REQUEST, "Invalid audio_id.", code="invalid_audio_id")

    try:
        from ai.speech import tts  # type: ignore[import-not-found]

        p = Path(tts.audio_path(safe_id, fmt=fmt))
        if p.is_file():
            return p
    except (ImportError, ModuleNotFoundError):
        pass
    except Exception as exc:
        logger.debug("tts.audio_path lookup error: %s", exc)

    cache_dir = Path(get_settings().AUDIO_CACHE_DIR)
    cand_fmt = cache_dir / f"{safe_id}_{fmt}.wav"
    if cand_fmt.is_file():
        return cand_fmt

    base_wav = cache_dir / f"{safe_id}.wav"
    if base_wav.is_file():
        if fmt == "u8_16k":
            return _convert_wav_to_u8_16k(base_wav, cand_fmt)
        return base_wav

    raise AppError(status.HTTP_404_NOT_FOUND, f"Audio '{safe_id}' not found.", code="audio_not_found")


def _convert_wav_to_u8_16k(src_wav: Path, dst_wav: Path) -> Path:
    """Convert 16-bit PCM WAV to unsigned 8-bit 16 kHz mono WAV for ESP32 DAC output."""
    with wave.open(str(src_wav), "rb") as rf:
        n_channels = rf.getnchannels()
        sampwidth = rf.getsampwidth()
        framerate = rf.getframerate()
        frames = rf.readframes(rf.getnframes())

    if sampwidth == 2:
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 1:
        samples = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise AppError(status.HTTP_400_BAD_REQUEST, "Unsupported WAV sample width.", code="invalid_wav")

    if n_channels > 1:
        samples = samples.reshape(-1, n_channels).mean(axis=1)

    if framerate != 16000 and len(samples) > 1:
        new_len = max(1, int(round(len(samples) * 16000 / framerate)))
        old_idx = np.linspace(0.0, 1.0, num=len(samples))
        new_idx = np.linspace(0.0, 1.0, num=new_len)
        samples = np.interp(new_idx, old_idx, samples)

    u8 = np.clip((samples * 127.0) + 128.0, 0, 255).astype(np.uint8)
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(1)
        wf.setframerate(16000)
        wf.writeframes(u8.tobytes())
    return dst_wav


def check_ai_health() -> dict[str, str]:
    """Return cached AI health immediately; dependency probes run off-request."""
    settings = get_settings()
    global _AI_HEALTH_CHECKED_AT, _AI_HEALTH_IN_FLIGHT
    now = time.monotonic()
    with _AI_HEALTH_LOCK:
        if not _AI_HEALTH_IN_FLIGHT and now - _AI_HEALTH_CHECKED_AT >= 15:
            _AI_HEALTH_IN_FLIGHT = True
            try:
                threading.Thread(target=_refresh_ai_health, daemon=True, name="hw2-ai-health").start()
            except Exception:
                _AI_HEALTH_IN_FLIGHT = False
        result = dict(_AI_HEALTH_STATE)
    result["model"] = settings.OLLAMA_MODEL
    return result


def _refresh_ai_health() -> None:
    """Probe AI dependencies in the background so offline services cannot stall API pages."""
    global _AI_HEALTH_CHECKED_AT, _AI_HEALTH_IN_FLIGHT, _AI_HEALTH_STATE
    result = {"ollama": "unavailable", "vector_db": "unavailable"}
    try:
        settings = get_settings()
        import httpx
        from ai.ollama.client import ollama_base_url_candidates

        timeout = httpx.Timeout(1.0, connect=0.4)
        for base_url in ollama_base_url_candidates(settings.OLLAMA_URL):
            try:
                response = httpx.get(
                    f"{base_url}/api/tags",
                    timeout=timeout,
                    trust_env=False,
                )
                if response.status_code != 200:
                    continue
                models = [
                    str(model.get("name", ""))
                    for model in response.json().get("models", [])
                    if model.get("name")
                ]
                configured_model = settings.OLLAMA_MODEL
                model_installed = configured_model in models or any(
                    name.startswith(configured_model) for name in models
                )
                result["ollama"] = "ok" if model_installed else "model_missing"
                break
            except Exception:
                continue

        try:
            from ai.config import AISettings
            from ai.vector_db.qdrant_store import QdrantVectorStore

            result["vector_db"] = QdrantVectorStore(AISettings()).health()
        except Exception:
            logger.debug("Vector database health probe failed", exc_info=True)
    except Exception:
        logger.debug("AI health refresh failed", exc_info=True)
    finally:
        with _AI_HEALTH_LOCK:
            _AI_HEALTH_STATE = result
            _AI_HEALTH_CHECKED_AT = time.monotonic()
            _AI_HEALTH_IN_FLIGHT = False
