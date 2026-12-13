"""Local Text-to-Speech via Piper ONNX with caching and ESP32 u8_16k PWM formatting."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

from ai.config import AISettings
from ai.speech import SpeechUnavailable


def convert_pcm16_wav_to_u8_16k(src_wav: Path, dst_wav: Path) -> Path:
    """Convert any 8/16-bit WAV file to unsigned 8-bit 16 kHz mono WAV for ESP32 LEDC PWM playback."""
    with wave.open(str(src_wav), "rb") as rf:
        channels = rf.getnchannels()
        width = rf.getsampwidth()
        rate = rf.getframerate()
        raw = rf.readframes(rf.getnframes())

    if width == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {width}")

    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)

    if rate != 16000 and len(samples) > 1:
        target_len = max(1, int(round(len(samples) * 16000 / rate)))
        samples = np.interp(
            np.linspace(0.0, 1.0, num=target_len),
            np.linspace(0.0, 1.0, num=len(samples)),
            samples,
        )

    u8_bytes = np.clip((samples * 127.0) + 128.0, 0, 255).astype(np.uint8).tobytes()
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dst_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(1)
        wf.setframerate(16000)
        wf.writeframes(u8_bytes)
    return dst_wav


def synthesize(text: str, settings: AISettings | None = None) -> str:
    """Synthesize speech locally with Piper ONNX; returns deterministic ``audio_id``."""
    cfg = settings or AISettings()
    if cfg.TTS_PROVIDER == "none":
        raise SpeechUnavailable("TTS_PROVIDER is set to 'none' in configuration.")

    cleaned = " ".join(text.strip().split())
    if not cleaned:
        raise SpeechUnavailable("Cannot synthesize empty text.")

    voice_path = Path(cfg.PIPER_VOICE)
    cache_dir = Path(cfg.AUDIO_CACHE_DIR)
    cache_dir.mkdir(parents=True, exist_ok=True)

    audio_id = hashlib.sha256(f"{voice_path.name}::{cleaned}".encode("utf-8")).hexdigest()[:20]
    pcm16_path = cache_dir / f"{audio_id}.wav"
    u8_path = cache_dir / f"{audio_id}_u8_16k.wav"

    if pcm16_path.is_file():
        if not u8_path.is_file():
            convert_pcm16_wav_to_u8_16k(pcm16_path, u8_path)
        return audio_id

    if not voice_path.is_file():
        raise SpeechUnavailable(
            f"Local Piper voice model not found at '{voice_path}'. "
            "Place an ONNX voice model in data/voices/ and set PIPER_VOICE in .env."
        )

    # Try Python piper library first, then CLI binary `piper`
    synthesized = False
    try:
        from piper.voice import PiperVoice  # type: ignore[import-not-found]

        voice = PiperVoice.load(str(voice_path))
        with wave.open(str(pcm16_path), "wb") as wf:
            voice.synthesize(cleaned, wf)
        synthesized = True
    except ImportError:
        piper_bin = shutil.which("piper")
        if piper_bin is None:
            raise SpeechUnavailable(
                "Piper TTS is not installed. Install locally with: pip install piper-tts"
            )
        proc = subprocess.run(
            [piper_bin, "--model", str(voice_path), "--output_file", str(pcm16_path)],
            input=cleaned.encode("utf-8"),
            capture_output=True,
            timeout=20,
            check=False,
        )
        if proc.returncode != 0 or not pcm16_path.is_file():
            raise SpeechUnavailable(f"Piper CLI synthesis failed: {proc.stderr.decode('utf-8', 'ignore')[:200]}")
        synthesized = True

    if not synthesized or not pcm16_path.is_file():
        raise SpeechUnavailable("Piper synthesis produced no output WAV.")

    convert_pcm16_wav_to_u8_16k(pcm16_path, u8_path)
    return audio_id


def audio_path(audio_id: str, fmt: str = "pcm16", settings: AISettings | None = None) -> Path:
    cfg = settings or AISettings()
    cache_dir = Path(cfg.AUDIO_CACHE_DIR)
    safe_id = "".join(c for c in audio_id if c.isalnum() or c in ("-", "_"))
    if not safe_id or safe_id != audio_id:
        raise ValueError("Invalid audio_id")

    base_wav = cache_dir / f"{safe_id}.wav"
    if not base_wav.is_file():
        raise FileNotFoundError(f"Cached WAV not found for audio_id={safe_id}")

    if fmt == "u8_16k":
        u8_wav = cache_dir / f"{safe_id}_u8_16k.wav"
        if not u8_wav.is_file():
            convert_pcm16_wav_to_u8_16k(base_wav, u8_wav)
        return u8_wav
    return base_wav
