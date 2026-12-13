"""Contract between the backend and the AI layer (normative).

The backend implements :class:`AssistantDataProvider` on top of PostgreSQL/SQLite and
passes it to :class:`ai.orchestrator.Assistant`. The AI layer NEVER queries the database
directly and NEVER fabricates physiological values: every number it reports about the
astronaut must come from a ``DataFact`` returned by the provider.

Entry points the backend relies on (implemented in the ``ai`` package):

* ``ai.config.AISettings``                      – pydantic-settings, reads env vars from .env.example
* ``ai.orchestrator.Assistant(settings)``
    ``.answer(question: str, astronaut_id: str | None, provider: AssistantDataProvider,
              channel: str = "app", speak: bool = False) -> AssistantAnswer``   (sync, thread-safe)
    ``.health() -> dict``                       – {"ollama": "ok|unavailable", "vector_db": "ok|empty|unavailable", "model": str}
* ``ai.speech.stt.transcribe(wav_bytes: bytes) -> str``      raises ``ai.speech.SpeechUnavailable``
* ``ai.speech.tts.synthesize(text: str) -> str``             returns audio_id; raises ``SpeechUnavailable``
* ``ai.speech.tts.audio_path(audio_id: str, fmt: str = "pcm16") -> pathlib.Path``  (fmt "u8_16k" for the ESP32)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Optional, Protocol, Sequence

Metric = Literal["hr", "spo2", "temp"]


@dataclass(frozen=True)
class DataFact:
    """A single, provenance-tagged statement derived from stored sensor data."""

    label: str                      # e.g. "Current heart rate"
    value: Optional[float | str]    # None when unavailable
    unit: str = ""                  # "bpm", "%", "°C", ""
    quality: str = "GOOD"           # Quality enum, or "N/A"
    measured_at: Optional[datetime] = None
    source: str = "sensor"          # "sensor" | "simulator" | "baseline" | "reminder" | "device"
    note: str = ""                  # e.g. "skin temperature, not core"


@dataclass(frozen=True)
class SeriesSummary:
    metric: Metric
    start: datetime
    end: datetime
    n_total: int
    n_good: int
    first: Optional[float]
    last: Optional[float]
    minimum: Optional[float]
    maximum: Optional[float]
    mean: Optional[float]
    median: Optional[float]
    slope_per_hour: Optional[float]
    source: str = "sensor"


@dataclass(frozen=True)
class ReminderInfo:
    reminder_id: str
    title: str
    category: str
    due_at: datetime
    status: str


@dataclass(frozen=True)
class SensorStatusInfo:
    metric_or_sensor: str           # "hr", "spo2", "temp", "max30102", ...
    health: str                     # SensorHealth or Quality enum value
    detail: str                     # human-readable explanation
    since: Optional[datetime] = None


class AssistantDataProvider(Protocol):
    def latest_vitals(self, astronaut_id: str) -> Sequence[DataFact]: ...
    def series_summary(self, astronaut_id: str, metric: Metric, start: datetime, end: datetime) -> SeriesSummary: ...
    def resting_summary(self, astronaut_id: str, metric: Metric, start: datetime, end: datetime) -> SeriesSummary:
        """Summary restricted to GOOD readings with activity REST."""
    def baseline_facts(self, astronaut_id: str) -> Sequence[DataFact]: ...
    def reminders(self, astronaut_id: str, statuses: Sequence[str] = ("scheduled", "due", "snoozed")) -> Sequence[ReminderInfo]: ...
    def sensor_status(self, astronaut_id: str) -> Sequence[SensorStatusInfo]: ...
    def astronaut_name(self, astronaut_id: str) -> Optional[str]: ...


@dataclass
class SourceRef:
    n: int
    title: str
    authors: str = ""
    year: Optional[int] = None
    doi: str = ""
    url: str = ""
    page: Optional[int] = None
    verification_status: str = "verified"
    chunk_id: str = ""
    relevance_score: float = 0.0


@dataclass
class AssistantAnswer:
    answer: str
    intent: str
    data_facts: list[DataFact] = field(default_factory=list)
    sources: list[SourceRef] = field(default_factory=list)
    model: Optional[str] = None
    used_llm: bool = False
    latency_ms: dict[str, float] = field(default_factory=dict)
    audio_id: Optional[str] = None
    disclaimer: str = (
        "Research prototype — not a medical device. Sensor values are labelled with their "
        "quality; research information is cited and is not a diagnosis."
    )
