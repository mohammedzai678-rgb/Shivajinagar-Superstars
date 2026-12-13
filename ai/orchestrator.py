"""AI Orchestrator for HW-2: deterministic telemetry responder, fact-guard, RAG & protocol gate."""
from __future__ import annotations

import re
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Sequence

from ai.config import AISettings
from ai.interfaces import (
    AssistantAnswer,
    AssistantDataProvider,
    DataFact,
    Metric,
    SeriesSummary,
    SourceRef,
)
from ai.ollama.client import OllamaClient, OllamaUnavailableError
from ai.rag.retriever import RAGRetriever, sanitize_citations

logger = logging.getLogger("hw2.ai.orchestrator")

QUALITY_GLOSSARY: dict[str, str] = {
    "GOOD": "All optical/thermal contact, perfusion, and motion stability checks passed.",
    "WARMUP": "Sensor was activated recently and DC/thermal baseline is still stabilizing (PPG ~8 s, skin temp ~30 s).",
    "NO_CONTACT": "Sensor is not making firm skin contact (infrared DC return or wrist temperature below skin threshold).",
    "LOW_PERFUSION": "Optical AC/DC perfusion index is too low—often caused by cold peripheral vasoconstriction or overtight strap.",
    "MOTION": "Accelerometer/gyroscope detected limb movement overlapping PPG pulse frequencies; gated to UNRELIABLE to prevent false alarms.",
    "IRREGULAR": "Inter-beat intervals or optical ratios were inconsistent across the measurement window.",
    "SATURATED": "Photodiode ADC saturated—typically caused by ambient cabin/sunlight leaking under a loose strap.",
    "DISCONNECTED": "I2C bus probe did not acknowledge or returned an unexpected part ID; inspect wiring.",
    "STALE": "No fresh GOOD measurement arrived within the freshness window (10 s HR/SpO2, 30 s skin temp).",
    "INVALID": "Sample fell outside physical plausibility bounds.",
}

WORD_NUMBERS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "twenty-four": 24,
}

NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])[-+]?\d+(?:\.\d+)?(?![A-Za-z0-9])")
METRIC_QUERY_TERMS: dict[Metric, tuple[str, ...]] = {
    "hr": ("heart rate", "heart", "pulse", " bpm", " hr"),
    "spo2": ("spo2", "oxygen", "saturation", "oximeter"),
    "temp": ("temperature", "temp", "thermal", "skin"),
}


def _is_personal_reading_question(question: str) -> bool:
    q = question.lower()
    personal_markers = (
        "my ", "your ", "current ", "latest ", "this reading", "these readings",
        "recent readings", "recent sensor data", "my reading", "my readings", "my vitals", "my sensor", "my data",
    )
    asks_personally = any(marker in q for marker in personal_markers)
    asks_about_metric = any(term in q for terms in METRIC_QUERY_TERMS.values() for term in terms)
    asks_about_all = any(term in q for term in ("readings", "vitals", "sensor data", "z-score", "z score"))
    return asks_personally and (asks_about_metric or asks_about_all)


def _question_metrics(question: str) -> list[Metric]:
    q = question.lower()
    selected = [metric for metric, terms in METRIC_QUERY_TERMS.items() if any(term in q for term in terms)]
    return selected or ["hr", "spo2", "temp"]


def parse_time_window(question: str, now: datetime | None = None) -> tuple[datetime, datetime, str]:
    """Parse natural-language time windows such as 'last six hours', 'yesterday', 'past 30 minutes'."""
    ref = now or datetime.now(timezone.utc)
    q = question.lower()

    if "yesterday" in q:
        today_midnight = ref.replace(hour=0, minute=0, second=0, microsecond=0)
        return today_midnight - timedelta(days=1), today_midnight, "yesterday (UTC)"

    m_num = re.search(r"(?:last|past|previous)\s+(\d+)\s*(minute|min|hour|hr|day)s?", q)
    if m_num:
        n = max(1, int(m_num.group(1)))
        unit = m_num.group(2)
        if unit.startswith("min"):
            return ref - timedelta(minutes=n), ref, f"last {n} minutes"
        if unit.startswith("day"):
            return ref - timedelta(days=n), ref, f"last {n} days"
        return ref - timedelta(hours=n), ref, f"last {n} hours"

    for word, val in WORD_NUMBERS.items():
        if re.search(rf"(?:last|past|previous)\s+{re.escape(word)}\s*(hour|hr)s?", q):
            return ref - timedelta(hours=val), ref, f"last {val} hours"
        if re.search(rf"(?:last|past|previous)\s+{re.escape(word)}\s*(day)s?", q):
            return ref - timedelta(days=val), ref, f"last {val} days"
        if re.search(rf"(?:last|past|previous)\s+{re.escape(word)}\s*(minute|min)s?", q):
            return ref - timedelta(minutes=val), ref, f"last {val} minutes"

    if "today" in q:
        today_midnight = ref.replace(hour=0, minute=0, second=0, microsecond=0)
        return today_midnight, ref, "today (UTC)"

    return ref - timedelta(hours=6), ref, "last 6 hours"


def detect_metric(question: str) -> Metric:
    q = question.lower()
    if any(k in q for k in ("spo2", "oxygen", "saturation", "oximet")):
        return "spo2"
    if any(k in q for k in ("temp", "thermal", "skin")):
        return "temp"
    return "hr"


def route_intent(question: str) -> str:
    """Deterministic low-latency intent router."""
    q = question.lower().strip()

    # 1. Research / spaceflight literature queries
    research_triggers = (
        "microgravity", "spaceflight", "long-duration", "orthostatic", "deconditioning",
        "radiation", "circadian", "documented effects", "literature", "research",
        "studies", "why does space", "cardiovascular health", "countermeasure",
        "thermoregulation in space", "pulse oximetry limitation", "space medicine",
        "signal quality", "pulse oximetry", "low perfusion", "spo2 quality",
        "sensor artefact", "sensor artifact", "wearable limitation",
    )
    if any(t in q for t in research_triggers):
        return "reading_research" if _is_personal_reading_question(q) else "research"

    # 2. Emergency guidance queries
    emergency_triggers = (
        "emergency", "sos", "chest pain", "dizzy", "faint", "hypoxia", "unconscious",
        "what should i do if", "protocol for", "urgent help",
    )
    if any(t in q for t in emergency_triggers):
        return "emergency_guidance"

    # 3. Sensor reliability / unreliable explanation queries
    if any(t in q for t in ("unreliable", "no contact", "poor contact", "sensor status", "disconnected", "artefact", "artifact", "why is my")):
        if any(s in q for s in ("unreliable", "sensor", "contact", "reading", "temp", "spo2", "heart", "signal", "watch")):
            return "sensor_status"

    # 4. Reminders
    if any(t in q for t in ("reminder", "pending", "due", "snooze", "schedule", "medication", "hydrate", "hydration task")):
        return "reminders"

    if any(t in q for t in (
        "summarize recent readings", "summary of recent readings", "summarize my readings",
        "summarize readings", "all my readings", "all readings", "all my vitals", "all vitals",
    )):
        return "vitals_overview"

    # 5. Resting summary (e.g. "What was my resting heart rate yesterday?")
    if "resting" in q and any(t in q for t in ("yesterday", "last", "past", "today", "was my", "average", "history")):
        return "resting_summary"

    # 6. Personal baseline metadata
    if any(t in q for t in ("my baseline", "personal baseline", "normal range", "baseline status", "baseline version")):
        return "baseline_info"

    # 7. Historical trend / change over time (e.g. "How has my SpO2 changed in the last six hours?")
    if any(t in q for t in ("changed", "trend", "last ", "past ", "yesterday", "over the", "history", "six hours", "24 hours")):
        if any(m in q for m in ("hr", "heart rate", "pulse", "spo2", "oxygen", "temp", "vital")):
            return "vitals_trend"

    if any(t in q for t in ("z-score", "z score")) and any(p in q for p in ("my ", "current", "latest", "reading")):
        return "current_vitals"

    # 8. Current live vitals (e.g. "What is my current heart rate?")
    if any(t in q for t in ("current", "my heart rate", "my hr", "my spo2", "my oxygen", "my temp", "my vitals", "my pulse", "my readings", "recent readings", "latest reading", "reading right now")):
        return "current_vitals"

    # Use RAG only for explicit research questions. General questions should not
    # be forced into an unrelated research excerpt when retrieval has no match.
    return "general"


def verify_no_invented_numbers(candidate_text: str, facts: Sequence[DataFact], allowed_extras: Sequence[str] = ()) -> bool:
    """Fact-guard: return False if ``candidate_text`` introduces any numeric value absent from ``facts``."""
    allowed_floats: list[float] = []
    for f in facts:
        if isinstance(f.value, (int, float)):
            allowed_floats.append(float(f.value))
        elif isinstance(f.value, str):
            for m in NUMBER_TOKEN_RE.findall(f.value):
                allowed_floats.append(float(m))
        for m in NUMBER_TOKEN_RE.findall(f.note or ""):
            allowed_floats.append(float(m))
    for extra in allowed_extras:
        for m in NUMBER_TOKEN_RE.findall(extra):
            allowed_floats.append(float(m))

    for tok in NUMBER_TOKEN_RE.findall(candidate_text):
        val = float(tok)
        if not any(abs(val - a) <= 0.11 for a in allowed_floats):
            return False
    return True


def _metric_display(metric: Metric) -> tuple[str, str]:
    if metric == "spo2":
        return "SpO2 (uncalibrated optical estimate)", "%"
    if metric == "temp":
        return "Wrist skin temperature (not core body temperature)", "°C"
    return "Heart rate", "bpm"


class Assistant:
    """Local AI Orchestrator strictly separating real sensor DataFacts from cited RAG literature."""

    def __init__(self, settings: AISettings | None = None) -> None:
        self.settings = settings or AISettings()
        self.ollama = OllamaClient(self.settings)
        self._retriever: RAGRetriever | None = None

    @property
    def retriever(self) -> RAGRetriever:
        """Create the retrieval stack only when a request actually needs it."""
        if self._retriever is None:
            self._retriever = RAGRetriever(self.settings)
        return self._retriever

    def health(self) -> dict[str, str]:
        return {
            "ollama": self.ollama.health(),
            "vector_db": self.retriever.store.health(),
            "model": self.settings.OLLAMA_MODEL,
        }

    def answer(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
        channel: str = "app",
        speak: bool = False,
    ) -> AssistantAnswer:
        t0 = time.perf_counter()
        intent = route_intent(question)

        if intent == "current_vitals":
            ans = self._handle_current_vitals(question, astronaut_id, provider)
        elif intent == "vitals_overview":
            ans = self._handle_vitals_overview(question, astronaut_id, provider)
        elif intent == "vitals_trend":
            ans = self._handle_series(question, astronaut_id, provider, resting_only=False)
        elif intent == "resting_summary":
            ans = self._handle_series(question, astronaut_id, provider, resting_only=True)
        elif intent == "baseline_info":
            ans = self._handle_baseline(astronaut_id, provider)
        elif intent == "reminders":
            ans = self._handle_reminders(astronaut_id, provider)
        elif intent == "sensor_status":
            ans = self._handle_sensor_status(question, astronaut_id, provider)
        elif intent == "emergency_guidance":
            ans = self._handle_emergency_guidance(question, astronaut_id, provider, channel=channel)
        elif intent == "reading_research":
            ans = self._handle_reading_research(question, astronaut_id, provider, channel=channel)
        elif intent == "general":
            ans = self._handle_general(question, channel=channel)
        else:
            ans = self._handle_research(question, channel=channel)

        if channel == "device" and len(ans.answer) > 480:
            ans.answer = ans.answer[:477].rstrip() + "..."

        if speak and ans.audio_id is None:
            try:
                from ai.speech import tts

                ans.audio_id = tts.synthesize(ans.answer)
            except Exception:
                ans.audio_id = None

        ans.latency_ms.setdefault("retrieval", 0.0)
        ans.latency_ms.setdefault("llm", 0.0)
        ans.latency_ms["total"] = round((time.perf_counter() - t0) * 1000.0, 2)
        return ans

    def _require_astronaut(self, astronaut_id: str | None, label: str) -> AssistantAnswer | None:
        if astronaut_id:
            return None
        return AssistantAnswer(
            answer=f"Your sensor data: No astronaut profile was linked to this request, so {label} cannot be read.",
            intent="missing_context",
        )

    def _handle_current_vitals(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
    ) -> AssistantAnswer:
        missing = self._require_astronaut(astronaut_id, "current vitals")
        if missing:
            return missing
        assert astronaut_id is not None

        facts = list(provider.latest_vitals(astronaut_id))
        if not facts or (len(facts) == 1 and facts[0].value is None):
            return AssistantAnswer(
                answer="Your sensor data: No genuine wearable readings are stored yet; simulated samples are excluded. Start monitoring on the watch to begin acquisition.",
                intent="current_vitals",
                data_facts=facts,
            )

        q_low = question.lower()
        selected = facts
        if "heart rate" in q_low or " hr" in q_low or "pulse" in q_low:
            filt = [f for f in facts if "heart" in f.label.lower() or f.unit == "bpm"]
            if filt:
                selected = filt
        elif "spo2" in q_low or "oxygen" in q_low:
            filt = [f for f in facts if "spo2" in f.label.lower() or f.unit == "%"]
            if filt:
                selected = filt
        elif "temp" in q_low:
            filt = [f for f in facts if "temp" in f.label.lower() or "°c" in f.unit.lower()]
            if filt:
                selected = filt

        parts: list[str] = []
        for f in selected:
            sim_tag = " [SIMULATED]" if f.source == "simulator" else ""
            if f.value is None or f.quality != "GOOD":
                val_txt = "unavailable" if f.value is None else f"{f.value} {f.unit}".strip()
                parts.append(f"{f.label}{sim_tag}: {val_txt} (UNRELIABLE — quality={f.quality})")
            else:
                note_txt = f" ({f.note})" if f.note else ""
                parts.append(f"{f.label}{sim_tag}: {f.value} {f.unit}".strip() + f" (quality=GOOD){note_txt}")

        return AssistantAnswer(
            answer="Your sensor data: " + "; ".join(parts) + ".",
            intent="current_vitals",
            data_facts=facts,
        )

    def _handle_series(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
        resting_only: bool,
    ) -> AssistantAnswer:
        intent = "resting_summary" if resting_only else "vitals_trend"
        missing = self._require_astronaut(astronaut_id, "historical vitals")
        if missing:
            missing.intent = intent
            return missing
        assert astronaut_id is not None

        metric = detect_metric(question)
        m_name, unit = _metric_display(metric)
        start, end, window_label = parse_time_window(question)

        summary: SeriesSummary = (
            provider.resting_summary(astronaut_id, metric, start, end)
            if resting_only
            else provider.series_summary(astronaut_id, metric, start, end)
        )

        facts = [
            DataFact(label=f"{m_name} median ({window_label})", value=summary.median, unit=unit, quality="GOOD" if summary.n_good else "N/A", measured_at=summary.end, source=summary.source),
            DataFact(label=f"{m_name} range ({window_label})", value=f"{summary.minimum} to {summary.maximum}" if summary.n_good else None, unit=unit, quality="GOOD" if summary.n_good else "N/A", measured_at=summary.end, source=summary.source),
            DataFact(label="Valid GOOD samples", value=f"{summary.n_good}/{summary.n_total}", quality="GOOD" if summary.n_good else "N/A", source=summary.source),
        ]

        if summary.n_good == 0:
            scope = "resting GOOD-quality" if resting_only else "GOOD-quality"
            return AssistantAnswer(
                answer=f"Your sensor data: No {scope} {m_name.lower()} measurements were recorded during {window_label} ({summary.n_total} raw samples inspected).",
                intent=intent,
                data_facts=facts,
            )

        sim_tag = " [SIMULATED]" if summary.source == "simulator" else ""
        if resting_only:
            text = (
                f"Your sensor data{sim_tag}: Resting {m_name.lower()} for {window_label} "
                f"had a median of {summary.median} {unit} (mean {summary.mean} {unit}, "
                f"range {summary.minimum}–{summary.maximum} {unit} across {summary.n_good} GOOD resting samples)."
            )
        else:
            delta_txt = ""
            if summary.first is not None and summary.last is not None:
                diff = round(summary.last - summary.first, 2)
                sign = "+" if diff >= 0 else ""
                delta_txt = f" moved from {summary.first} to {summary.last} {unit} ({sign}{diff} {unit}),"
            text = (
                f"Your sensor data{sim_tag}: Over the {window_label}, {m_name.lower()}{delta_txt} "
                f"median {summary.median} {unit}, range {summary.minimum}–{summary.maximum} {unit} "
                f"({summary.n_good}/{summary.n_total} GOOD samples; unreliable readings excluded)."
            )

        return AssistantAnswer(answer=text, intent=intent, data_facts=facts)

    def _summary_facts(
        self, metric: Metric, summary: SeriesSummary, window_label: str
    ) -> list[DataFact]:
        metric_name, unit = _metric_display(metric)
        quality = "GOOD" if summary.n_good else "N/A"
        facts = [
            DataFact(
                label=f"{metric_name} median ({window_label})",
                value=summary.median,
                unit=unit,
                quality=quality,
                measured_at=summary.end,
                source="sensor",
                note="Calculated from GOOD genuine wearable samples; simulator data excluded.",
            ),
            DataFact(
                label=f"{metric_name} range ({window_label})",
                value=f"{summary.minimum} to {summary.maximum}" if summary.n_good else None,
                unit=unit,
                quality=quality,
                measured_at=summary.end,
                source="sensor",
                note="Minimum to maximum across GOOD genuine wearable samples.",
            ),
            DataFact(
                label=f"{metric_name} quality-passing samples",
                value=f"{summary.n_good}/{summary.n_total}",
                quality=quality,
                measured_at=summary.end,
                source="sensor",
                note="GOOD genuine samples / all genuine hardware samples inspected; simulator excluded.",
            ),
        ]
        if summary.slope_per_hour is not None:
            facts.append(
                DataFact(
                    label=f"{metric_name} trend rate ({window_label})",
                    value=summary.slope_per_hour,
                    unit=f"{unit}/hour",
                    quality="GOOD",
                    measured_at=summary.end,
                    source="sensor",
                    note="Linear trend calculated from GOOD genuine wearable samples.",
                )
            )
        return facts

    def _handle_vitals_overview(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
    ) -> AssistantAnswer:
        missing = self._require_astronaut(astronaut_id, "recent sensor readings")
        if missing:
            missing.intent = "vitals_overview"
            return missing
        assert astronaut_id is not None

        start, end, window_label = parse_time_window(question)
        summaries = [
            (metric, provider.series_summary(astronaut_id, metric, start, end))
            for metric in ("hr", "spo2", "temp")
        ]
        facts = [
            fact
            for metric, summary in summaries
            for fact in self._summary_facts(metric, summary, window_label)
        ]
        phrases: list[str] = []
        for metric, summary in summaries:
            metric_name, unit = _metric_display(metric)
            if summary.n_good:
                phrases.append(
                    f"{metric_name}: median {summary.median} {unit}, range {summary.minimum}–{summary.maximum} {unit}, "
                    f"{summary.n_good}/{summary.n_total} GOOD genuine samples"
                )
            elif summary.n_total:
                phrases.append(
                    f"{metric_name}: no GOOD samples ({summary.n_total} genuine hardware samples inspected)"
                )
            else:
                phrases.append(f"{metric_name}: no genuine hardware samples stored")

        return AssistantAnswer(
            answer=f"Stored sensor summary for {window_label} (simulated samples excluded): " + "; ".join(phrases) + ".",
            intent="vitals_overview",
            data_facts=facts,
        )

    def _handle_reading_research(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
        channel: str,
    ) -> AssistantAnswer:
        facts: list[DataFact] = []
        if astronaut_id:
            selected_metrics = set(_question_metrics(question))
            q_low = question.lower()
            historical = any(
                term in q_low
                for term in ("last ", "past ", "yesterday", "today", "recent readings", "recent sensor data", "trend", "changed", "history", "average", "median", "range")
            )
            if historical:
                start, end, window_label = parse_time_window(question)
                for metric in ("hr", "spo2", "temp"):
                    if metric not in selected_metrics:
                        continue
                    summary = provider.series_summary(astronaut_id, metric, start, end)
                    facts.extend(self._summary_facts(metric, summary, window_label))
            else:
                metric_labels = {
                    "hr": "heart rate",
                    "spo2": "spo2",
                    "temp": "temperature",
                }
                facts = [
                    fact
                    for fact in provider.latest_vitals(astronaut_id)
                    if any(
                        metric_labels[metric] in fact.label.lower()
                        for metric in selected_metrics
                    )
                ]
        else:
            facts = [
                DataFact(
                    label="Genuine sensor readings",
                    value=None,
                    quality="N/A",
                    source="sensor",
                    note="No crew profile was linked to this request, so personal readings are unavailable.",
                )
            ]
        return self._handle_research(question, channel, data_facts=facts)

    def _handle_baseline(self, astronaut_id: str | None, provider: AssistantDataProvider) -> AssistantAnswer:
        missing = self._require_astronaut(astronaut_id, "personal baseline")
        if missing:
            missing.intent = "baseline_info"
            return missing
        assert astronaut_id is not None

        facts = list(provider.baseline_facts(astronaut_id))
        if not facts:
            return AssistantAnswer(
                answer="Your sensor data: Personal baseline is still in learning mode with no established parameters yet.",
                intent="baseline_info",
            )
        summary = "; ".join(
            f"{f.label}: {f.value} {f.unit}".strip() + (f" ({f.note})" if f.note else "")
            for f in facts
        )
        return AssistantAnswer(answer=f"Your sensor data: {summary}.", intent="baseline_info", data_facts=facts)

    def _handle_reminders(self, astronaut_id: str | None, provider: AssistantDataProvider) -> AssistantAnswer:
        missing = self._require_astronaut(astronaut_id, "reminders")
        if missing:
            missing.intent = "reminders"
            return missing
        assert astronaut_id is not None

        rems = list(provider.reminders(astronaut_id))
        facts = [
            DataFact(
                label=f"{r.category}: {r.title}",
                value=r.status,
                quality="GOOD",
                measured_at=r.due_at,
                source="reminder",
            )
            for r in rems
        ]
        if not rems:
            return AssistantAnswer(
                answer="Your schedule: You have no pending scheduled, due, or snoozed reminders.",
                intent="reminders",
                data_facts=[],
            )
        items = "; ".join(
            f"{r.title} [{r.category}, {r.status}, due {r.due_at.strftime('%H:%M UTC')}]"
            for r in rems[:5]
        )
        return AssistantAnswer(
            answer=f"Your schedule: You have {len(rems)} pending reminder(s) — {items}.",
            intent="reminders",
            data_facts=facts,
        )

    def _handle_sensor_status(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
    ) -> AssistantAnswer:
        missing = self._require_astronaut(astronaut_id, "sensor quality status")
        if missing:
            missing.intent = "sensor_status"
            return missing
        assert astronaut_id is not None

        statuses = list(provider.sensor_status(astronaut_id))
        facts = [
            DataFact(
                label=s.metric_or_sensor,
                value=s.health,
                quality=s.health,
                measured_at=s.since,
                source="device",
                note=s.detail,
            )
            for s in statuses
        ]

        q_low = question.lower()
        focus_key = None
        if "temp" in q_low:
            focus_key = "temp"
        elif "spo2" in q_low or "oxygen" in q_low:
            focus_key = "spo2"
        elif "heart" in q_low or " hr" in q_low:
            focus_key = "hr"

        relevant = [s for s in statuses if focus_key and focus_key in s.metric_or_sensor.lower()] or statuses
        if not relevant:
            return AssistantAnswer(
                answer="Your device status: No wearable telemetry has been received yet to assess sensor contact.",
                intent="sensor_status",
            )

        explanations: list[str] = []
        for s in relevant[:4]:
            glossary = QUALITY_GLOSSARY.get(s.health.upper(), "")
            extra = f" ({glossary})" if glossary and glossary.lower() not in s.detail.lower() else ""
            explanations.append(f"{s.metric_or_sensor}: {s.health} — {s.detail}{extra}")

        return AssistantAnswer(
            answer="Your device status: " + " | ".join(explanations),
            intent="sensor_status",
            data_facts=facts,
        )

    def _handle_emergency_guidance(
        self,
        question: str,
        astronaut_id: str | None,
        provider: AssistantDataProvider,
        channel: str,
    ) -> AssistantAnswer:
        t_ret0 = time.perf_counter()
        facts: list[DataFact] = []
        if astronaut_id:
            facts = list(provider.latest_vitals(astronaut_id))

        escalation_prefix = (
            "EMERGENCY NOTICE: If you are experiencing medical symptoms or distress, "
            "hold the physical SOS button (3 s) on your watch immediately and contact Mission Control / Flight Surgeon. "
        )

        # Gate strictly to approval_status == "approved" operational protocols!
        try:
            bundle = self.retriever.retrieve(
                query=question,
                top_k=3,
                document_type="protocol",
                only_approved_protocols=True,
            )
        except Exception:
            logger.exception("Approved protocol retrieval failed")
            return AssistantAnswer(
                answer=(
                    escalation_prefix
                    + "The approved local protocol library could not be searched. "
                    "Contact Mission Control / Flight Surgeon and follow your emergency plan."
                ),
                intent="emergency_guidance",
                data_facts=facts,
                sources=[],
                latency_ms={"retrieval": round((time.perf_counter() - t_ret0) * 1000.0, 2), "llm": 0.0},
            )
        ret_ms = round((time.perf_counter() - t_ret0) * 1000.0, 2)

        if not bundle.chunks:
            return AssistantAnswer(
                answer=(
                    escalation_prefix
                    + "No approved medical-officer protocol matches this query in the local operational library; "
                    "unapproved clinical drafts are blocked by safety policy."
                ),
                intent="emergency_guidance",
                data_facts=facts,
                sources=[],
                latency_ms={"retrieval": ret_ms, "llm": 0.0},
            )

        top = bundle.chunks[0]
        snippet = top.content.replace("\n", " ").strip()
        if channel == "device":
            snippet = snippet[:220]
        else:
            snippet = snippet[:520]
        text = f"{escalation_prefix}Approved Protocol [{bundle.sources[0].n}] ({top.title}): {snippet}"
        return AssistantAnswer(
            answer=text,
            intent="emergency_guidance",
            data_facts=facts,
            sources=[bundle.sources[0]],
            latency_ms={"retrieval": ret_ms, "llm": 0.0},
        )

    @staticmethod
    def _format_sensor_facts(facts: Sequence[DataFact]) -> str:
        parts = []
        for fact in facts:
            if fact.value is None:
                value = f"unavailable (quality={fact.quality})"
            else:
                value = f"{fact.value} {fact.unit}".strip() + f" (quality={fact.quality})"
            parts.append(f"{fact.label}: {value}")
        return "Genuine stored sensor data (simulator excluded): " + "; ".join(parts) + "."

    def _handle_research(
        self,
        question: str,
        channel: str,
        data_facts: Sequence[DataFact] = (),
    ) -> AssistantAnswer:
        t_ret0 = time.perf_counter()
        try:
            bundle = self.retriever.retrieve(query=question, top_k=self.settings.RAG_TOP_K)
        except Exception:
            ret_ms = round((time.perf_counter() - t_ret0) * 1000.0, 2)
            logger.exception("Research retrieval failed")
            if data_facts:
                return AssistantAnswer(
                    answer=self._format_sensor_facts(data_facts) + " The verified research library could not be searched.",
                    intent="research",
                    data_facts=list(data_facts),
                    latency_ms={"retrieval": ret_ms, "llm": 0.0},
                )
            general = self._handle_general(question, channel=channel)
            general.intent = "research"
            general.answer = "The verified research library could not be searched. General answer: " + general.answer
            general.latency_ms["retrieval"] = ret_ms
            return general
        ret_ms = round((time.perf_counter() - t_ret0) * 1000.0, 2)

        if not bundle.chunks:
            if data_facts:
                return AssistantAnswer(
                    answer=self._format_sensor_facts(data_facts) + " No verified research source matched the question.",
                    intent="research",
                    data_facts=list(data_facts),
                    latency_ms={"retrieval": ret_ms, "llm": 0.0},
                )
            general = self._handle_general(question, channel=channel)
            general.intent = "research"
            general.answer = "No verified research source matched this question. General answer: " + general.answer
            general.latency_ms["retrieval"] = ret_ms
            return general

        max_words = "32 words" if data_facts else "12 words"
        max_toks = (64 if channel == "device" else 48) if data_facts else (16 if channel == "device" else 20)
        data_context = ""
        if data_facts:
            fact_lines = []
            for fact in data_facts:
                measured_at = fact.measured_at.isoformat() if fact.measured_at else "time unavailable"
                value = "unavailable" if fact.value is None else f"{fact.value} {fact.unit}".strip()
                fact_lines.append(
                    f"- {fact.label}: {value}; quality={fact.quality}; measured_at={measured_at}; {fact.note}"
                )
            data_context = (
                "\nGenuine Sensor Facts from the server database (simulator rows excluded):\n"
                + "\n".join(fact_lines)
                + "\n"
            )
        system_prompt = (
            "You are the HW-2 Aerospace Biomedical Research Assistant running locally on a spaceflight base station. "
            "Use the numbered Verified Research Context only for scientific claims and cite them with [n]. "
            "When Genuine Sensor Facts are supplied, use those exact values only for the crew's readings; "
            "never infer missing values or mix simulated readings into them. Mention quality and time when relevant. "
            "Do not repeat paper titles, author names, or years; the source list is shown separately. "
            "NEVER invent papers, authors, DOIs, citations, or astronaut sensor values, and NEVER give a medical diagnosis. "
            f"Use one concise, complete sentence under {max_words}. Output only the conclusion and citation marker. Finish with a period."
        )
        user_prompt = (
            f"Verified Research Context:\n{bundle.context_block}\n"
            f"{data_context}\n"
            f"Question: {question}\n"
            f"Answer in one short complete sentence under {max_words}; cite research claims and end with a period. "
            "Example format: Microgravity shifts fluids and alters cardiovascular control [1]. Do not include bibliography details:"
        )

        t_llm0 = time.perf_counter()
        try:
            raw_reply, model_used = self.ollama.generate(
                prompt=user_prompt,
                system_prompt=system_prompt,
                max_tokens=max_toks,
                temperature=0.1,
            )
            llm_ms = round((time.perf_counter() - t_llm0) * 1000.0, 2)
            cleaned_reply, cited_sources = sanitize_citations(raw_reply.replace("\uFFFD", ""), bundle.sources)
            if cited_sources and not any(f"[{s.n}]" in cleaned_reply for s in cited_sources):
                cleaned_reply = f"{cleaned_reply.rstrip(' .')} [{cited_sources[0].n}]"
            if cleaned_reply and cleaned_reply[-1] not in ".!?":
                cleaned_reply += "."
            if not cleaned_reply.lower().startswith("research:"):
                cleaned_reply = f"Research: {cleaned_reply}"
            if data_facts and not verify_no_invented_numbers(
                cleaned_reply,
                data_facts,
                allowed_extras=[str(source.n) for source in bundle.sources],
            ):
                cleaned_reply = (
                    self._format_sensor_facts(data_facts)
                    + f" Research context is available in source [{bundle.sources[0].n}]."
                )
                cited_sources = [bundle.sources[0]]
            return AssistantAnswer(
                answer=cleaned_reply,
                intent="research",
                data_facts=list(data_facts),
                sources=cited_sources,
                model=model_used,
                used_llm=True,
                latency_ms={"retrieval": ret_ms, "llm": llm_ms},
            )
        except OllamaUnavailableError:
            llm_ms = round((time.perf_counter() - t_llm0) * 1000.0, 2)
            # Offline extractive RAG fallback so verified citations still work even when Ollama daemon is stopped
            excerpts: list[str] = []
            for idx, ch in enumerate(bundle.chunks[:2], start=1):
                cite_n = next((s.n for s in bundle.sources if s.title == ch.title), idx)
                sent = ch.content.replace("\n", " ").strip()
                excerpts.append(f"[{cite_n}] {ch.title}: {sent[:200].rstrip()}...")
            fallback_txt = "Research (extractive local RAG — Ollama offline): " + " ".join(excerpts)
            cleaned_fb, cited_sources = sanitize_citations(fallback_txt, bundle.sources)
            return AssistantAnswer(
                answer=cleaned_fb,
                intent="research",
                data_facts=list(data_facts),
                sources=cited_sources,
                model=None,
                used_llm=False,
                latency_ms={"retrieval": ret_ms, "llm": llm_ms},
            )

    def _handle_general(self, question: str, channel: str) -> AssistantAnswer:
        """Answer broad questions directly without requiring a RAG match."""
        max_words = "25 words" if channel == "device" else "40 words"
        max_toks = 36 if channel == "device" else 56
        system_prompt = (
            "You are the HW-2 local assistant. Answer the user's question directly and helpfully, "
            "including general knowledge and non-medical topics. Keep it concise and practical. "
            "Do not claim to have searched sources or invent citations, personal readings, or device status. "
            "For health topics, provide general information without diagnosing and point to a clinician "
            "when personal medical advice is needed. If uncertain, say what is uncertain. "
            f"Keep the answer under {max_words}."
        )
        t0 = time.perf_counter()
        try:
            answer, model_used = self.ollama.generate(
                prompt=f"Question: {question}\nAnswer in one or two complete sentences:",
                system_prompt=system_prompt,
                max_tokens=max_toks,
                temperature=0.2,
            )
            return AssistantAnswer(
                answer=answer,
                intent="general",
                sources=[],
                model=model_used,
                used_llm=True,
                latency_ms={"retrieval": 0.0, "llm": round((time.perf_counter() - t0) * 1000.0, 2)},
            )
        except OllamaUnavailableError:
            return AssistantAnswer(
                answer="The local assistant model is unavailable right now. Mission Control can still display readings and device status.",
                intent="general",
                sources=[],
                used_llm=False,
                latency_ms={"retrieval": 0.0, "llm": round((time.perf_counter() - t0) * 1000.0, 2)},
            )
