"""Local Speech-to-Text via faster-whisper + lightweight energy Voice Activity Detection."""
from __future__ import annotations

import io
import tempfile
import threading
import wave
from pathlib import Path

import numpy as np

from ai.config import AISettings
from ai.speech import SpeechUnavailable

_MODEL_LOCK = threading.Lock()
_WHISPER_MODELS: dict[str, object] = {}


def detect_voice_activity(wav_bytes: bytes, rms_threshold: float = 0.012) -> tuple[bool, float]:
    """Simple RMS energy Voice Activity Detector (VAD) over WAV PCM frames."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sampwidth = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if not frames:
        return False, 0.0
    if sampwidth == 2:
        arr = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 1:
        arr = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise SpeechUnavailable(f"Unsupported WAV sample width: {sampwidth} bytes")
    if len(arr) == 0:
        return False, 0.0
    rms = float(np.sqrt(np.mean(arr * arr)))
    return rms >= rms_threshold, round(rms, 5)


def transcribe(wav_bytes: bytes, settings: AISettings | None = None) -> str:
    """Transcribe WAV audio bytes locally using faster-whisper."""
    cfg = settings or AISettings()
    if cfg.STT_PROVIDER == "none":
        raise SpeechUnavailable("STT_PROVIDER is set to 'none' in configuration.")

    has_speech, rms = detect_voice_activity(wav_bytes)
    if not has_speech:
        raise SpeechUnavailable(f"No speech energy detected in audio buffer (RMS={rms} < threshold).")

    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SpeechUnavailable(
            "faster-whisper is not installed. Install locally with: pip install faster-whisper"
        ) from exc

    model_name = cfg.STT_MODEL or "base.en"
    with _MODEL_LOCK:
        model = _WHISPER_MODELS.get(model_name)
        if model is None:
            try:
                model = WhisperModel(model_name, device="auto", compute_type="int8")
            except Exception as exc:
                raise SpeechUnavailable(f"Could not initialize faster-whisper model '{model_name}': {exc}") from exc
            _WHISPER_MODELS[model_name] = model

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav_bytes)
        tmp_path = Path(tmp.name)

    try:
        segments, _info = model.transcribe(str(tmp_path), beam_size=2, vad_filter=True)  # type: ignore[attr-defined]
        transcript = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        if not transcript:
            raise SpeechUnavailable("No intelligible speech recognized in recording.")
        return transcript
    finally:
        tmp_path.unlink(missing_ok=True)
