"""Tests for the HW-2 AI layer: embeddings, chunking, ingestion, retrieval, citations,
intent routing, fact-guard, protocol approval gating, and RL safety constraints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Sequence

import pytest

from ai.config import AISettings
from ai.embeddings.provider import HashingEmbedder
from ai.interfaces import DataFact, ReminderInfo, SensorStatusInfo, SeriesSummary, SourceRef
from ai.orchestrator import Assistant, parse_time_window, route_intent, verify_no_invented_numbers
from ai.rag.chunker import ExtractedPage, chunk_pages, parse_yaml_front_matter
from ai.rag.ingestion import ingest_knowledge_base
from ai.rag.retriever import sanitize_citations
from ai.rl.reminder_bandit import (
    RLSafetyViolationError,
    ReminderContext,
    SafeLinUCBReminderBandit,
    enforce_rl_safety_constraints,
    evaluate_ips_offline,
    generate_synthetic_experiment_logs,
)
from ai.vector_db.qdrant_store import close_all_qdrant_clients

NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)


class FakeProvider:
    """Deterministic provider — the AI layer must only ever report these values."""

    def latest_vitals(self, astronaut_id: str) -> Sequence[DataFact]:
        return [
            DataFact("Heart rate", 67.0, "bpm", "GOOD", NOW, "sensor"),
            DataFact("SpO2", 97.0, "%", "GOOD", NOW, "sensor", "uncalibrated"),
            DataFact("Skin temperature", None, "°C", "NO_CONTACT", NOW, "sensor", "skin, not core"),
        ]

    def series_summary(self, astronaut_id, metric, start, end) -> SeriesSummary:
        return SeriesSummary(metric, start, end, 21600, 20000, 97.4, 96.8, 95.9, 98.1, 97.2, 97.3, -0.1)

    def resting_summary(self, astronaut_id, metric, start, end) -> SeriesSummary:
        return SeriesSummary(metric, start, end, 3000, 2800, 62.0, 61.0, 57.0, 66.0, 61.4, 61.5, 0.0)

    def baseline_facts(self, astronaut_id: str) -> Sequence[DataFact]:
        return [DataFact("Resting HR baseline", 61.5, "bpm", "GOOD", NOW, "baseline", "version 3")]

    def reminders(self, astronaut_id, statuses=("scheduled", "due", "snoozed")) -> Sequence[ReminderInfo]:
        return [ReminderInfo("r1", "Hydrate 350 mL", "hydration", NOW + timedelta(minutes=20), "scheduled")]

    def sensor_status(self, astronaut_id: str) -> Sequence[SensorStatusInfo]:
        return [SensorStatusInfo("temp", "NO_CONTACT", "Wrist skin temperature below contact threshold", NOW)]

    def astronaut_name(self, astronaut_id: str):
        return "Test Astronaut"


@pytest.fixture()
def corpus(tmp_path: Path) -> Path:
    kb = tmp_path / "knowledge_base"
    (kb / "documents" / "notes").mkdir(parents=True)
    (kb / "protocols").mkdir(parents=True)
    (kb / "documents" / "notes" / "hughson2018heart.md").write_text(
        "---\nsource_id: hughson2018heart\ntitle: \"Heart in space\"\nauthors: [\"Hughson RL\", \"Helm A\", \"Durante M\"]\n"
        "year: 2018\npublisher: Nature Reviews Cardiology\ndoi: 10.1038/nrcardio.2017.157\n"
        "document_type: curated_summary\ntopics: [spaceflight_cardiovascular]\nverification_status: verified\n---\n"
        "# Summary\nProlonged microgravity causes cephalad fluid shifts, cardiovascular deconditioning and "
        "orthostatic intolerance after landing; exercise countermeasures mitigate cardiovascular adaptation.\n",
        encoding="utf-8",
    )
    (kb / "documents" / "notes" / "allen2007ppg.md").write_text(
        "---\nsource_id: allen2007ppg\ntitle: \"Photoplethysmography and its application\"\nauthors: [\"Allen J\"]\n"
        "year: 2007\ndocument_type: curated_summary\ntopics: [spo2_monitoring]\nverification_status: verified\n---\n"
        "# Summary\nPhotoplethysmography signals are degraded by motion artefacts, poor contact and low perfusion.\n",
        encoding="utf-8",
    )
    (kb / "protocols" / "sos.md").write_text(
        "---\nprotocol_id: proto_sos\ntitle: SOS Activation\napproval_status: approved\n---\n"
        "# SOS\nHold the SOS button for 3 seconds to trigger an emergency SOS; countdown can be cancelled.\n",
        encoding="utf-8",
    )
    (kb / "protocols" / "draft.md").write_text(
        "---\nprotocol_id: proto_draft\ntitle: Draft clinical emergency triage\napproval_status: draft_requires_medical_officer_approval\n---\n"
        "# Draft\nClinical emergency chest pain triage steps pending approval.\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture()
def settings(tmp_path: Path) -> AISettings:
    close_all_qdrant_clients()
    s = AISettings(
        QDRANT_URL="",
        QDRANT_PATH=str(tmp_path / "qdrant"),
        QDRANT_COLLECTION="test_kb",
        EMBEDDING_PROVIDER="hashing",
        OLLAMA_URL="http://127.0.0.1:9",  # unreachable -> deterministic offline paths
        TTS_PROVIDER="none",
    )
    yield s
    close_all_qdrant_clients()


def test_hashing_embedder_deterministic_and_normalized():
    e = HashingEmbedder(dim=256)
    a, b = e.embed_query("cardiovascular deconditioning"), e.embed_query("cardiovascular deconditioning")
    assert a == b
    assert abs(sum(x * x for x in a) - 1.0) < 1e-5


def test_front_matter_and_chunk_page_tracking():
    meta, body = parse_yaml_front_matter("---\ntitle: \"T\"\nyear: 2020\ntopics: [a, b]\n---\n# H\ntext")
    assert meta["year"] == 2020 and meta["topics"] == ["a", "b"] and body.startswith("# H")
    pages = [ExtractedPage(1, "Para one. " * 60), ExtractedPage(2, "Para two. " * 60)]
    chunks = chunk_pages("src", pages, {"title": "T"}, max_chars=300, overlap=50)
    assert {c.page for c in chunks} == {1, 2}
    assert len({c.chunk_id for c in chunks}) == len(chunks)


def test_ingestion_idempotent_and_retrieval_cites(corpus: Path, settings: AISettings):
    r1 = ingest_knowledge_base(corpus, settings, rebuild=True, include_docs=False, sync_sql_metadata=False)
    r2 = ingest_knowledge_base(corpus, settings, rebuild=False, include_docs=False, sync_sql_metadata=False)
    assert r1["chunks_upserted"] > 0
    assert r1["total_collection_chunks"] == r2["total_collection_chunks"]  # deterministic ids -> no duplicates

    a = Assistant(settings)
    ans = a.answer("What are the documented effects of prolonged microgravity on cardiovascular health?", "AST-001", FakeProvider())
    assert ans.intent == "research"
    assert ans.sources, "research answers must cite retrieved sources"
    assert any("Heart in space" in s.title for s in ans.sources)
    assert ans.used_llm is False  # Ollama unreachable -> extractive fallback


def test_citation_sanitizer_removes_hallucinated_numbers():
    srcs = [SourceRef(1, "A"), SourceRef(2, "B")]
    text, used = sanitize_citations("Claim [1]. Fake [7]. Other [2].", srcs)
    assert "[7]" not in text and [s.n for s in used] == [1, 2]


@pytest.mark.parametrize(
    "q,intent",
    [
        ("What is my current heart rate?", "current_vitals"),
        ("How has my SpO2 changed in the last six hours?", "vitals_trend"),
        ("What was my resting heart rate yesterday?", "resting_summary"),
        ("Do I have any pending reminders?", "reminders"),
        ("Explain why my temperature reading is unreliable.", "sensor_status"),
        ("What are the documented effects of prolonged microgravity on cardiovascular health?", "research"),
    ],
)
def test_intent_routing_spec_examples(q: str, intent: str):
    assert route_intent(q) == intent


def test_time_window_parsing():
    s, e, label = parse_time_window("last six hours", now=NOW)
    assert e - s == timedelta(hours=6)
    s, e, _ = parse_time_window("yesterday", now=NOW)
    assert e - s == timedelta(days=1) and e.hour == 0


def test_personal_answers_use_only_provider_facts(settings: AISettings):
    a = Assistant(settings)
    p = FakeProvider()
    hr = a.answer("What is my current heart rate?", "AST-001", p)
    assert "67.0" in hr.answer and "Your sensor data" in hr.answer
    tmp = a.answer("Explain why my temperature reading is unreliable.", "AST-001", p)
    assert "NO_CONTACT" in tmp.answer
    trend = a.answer("How has my SpO2 changed in the last six hours?", "AST-001", p)
    assert "97.4" in trend.answer and "96.8" in trend.answer
    rest = a.answer("What was my resting heart rate yesterday?", "AST-001", p)
    assert "61.5" in rest.answer
    rem = a.answer("Do I have any pending reminders?", "AST-001", p)
    assert "Hydrate" in rem.answer
    for ans in (hr, tmp, rest):
        assert verify_no_invented_numbers(ans.answer.split("(")[0], ans.data_facts)


def test_fact_guard_rejects_invented_numbers():
    facts = [DataFact("Heart rate", 67.0, "bpm")]
    assert verify_no_invented_numbers("Your heart rate is 67 bpm", facts)
    assert not verify_no_invented_numbers("Your heart rate is 88 bpm", facts)


def test_emergency_guidance_only_uses_approved_protocols(corpus: Path, settings: AISettings):
    ingest_knowledge_base(corpus, settings, rebuild=True, include_docs=False, sync_sql_metadata=False)
    a = Assistant(settings)
    ans = a.answer("What should I do if I have chest pain emergency?", "AST-001", FakeProvider())
    assert ans.intent == "emergency_guidance"
    assert "SOS" in ans.answer
    assert "Draft clinical" not in ans.answer
    assert all("Draft" not in s.title for s in ans.sources)


def test_device_channel_truncates_to_480(settings: AISettings):
    a = Assistant(settings)
    ans = a.answer("Do I have any pending reminders?", "AST-001", FakeProvider(), channel="device")
    assert len(ans.answer) <= 480


def test_rl_safety_constraints_and_offline_eval():
    with pytest.raises(RLSafetyViolationError):
        enforce_rl_safety_constraints("medication")
    with pytest.raises(RLSafetyViolationError):
        enforce_rl_safety_constraints("hydration", target_subsystem="alert_thresholds")
    with pytest.raises(RLSafetyViolationError):
        enforce_rl_safety_constraints("hydration", target_subsystem="sos")

    logs = generate_synthetic_experiment_logs(n=300, seed=3)
    bandit = SafeLinUCBReminderBandit()
    assert bandit.fit_offline(logs[:200]) == 200
    rec = bandit.recommend(ReminderContext("exercise", 14, "VIGOROUS", 0.7, 1))
    assert rec.requires_human_approval is True
    assert rec.recommended_offset_min in (-15, 0, 15, 30)
    with pytest.raises(RLSafetyViolationError):
        bandit.recommend(ReminderContext("sleep", 22, "REST", 0.9, 0))
    res = evaluate_ips_offline(bandit, logs[200:])
    assert res["n_eval"] == 100.0
