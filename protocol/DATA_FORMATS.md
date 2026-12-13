# Knowledge-base & Test-vector Formats (Normative)

## 1. `knowledge_base/research_sources.json`

```json
{
  "schema_version": 1,
  "generated": "2026-12-09",
  "categories": {
    "spaceflight_cardiovascular": "Spaceflight cardiovascular physiology",
    "heart_rate_monitoring": "Heart-rate monitoring",
    "spo2_monitoring": "Oxygen saturation monitoring",
    "thermoregulation": "Thermoregulation",
    "microgravity_cardiovascular_adaptation": "Microgravity and cardiovascular adaptation",
    "activity_exercise": "Astronaut activity and exercise",
    "sleep_circadian": "Sleep and circadian rhythms",
    "long_duration_spaceflight": "Long-duration spaceflight",
    "monitoring_technologies": "Physiological monitoring technologies",
    "space_medicine_emergency": "Space medicine and emergency procedures",
    "radiation_health": "Radiation-related health research",
    "sensor_reliability_signal_processing": "Sensor reliability and signal processing"
  },
  "sources": [
    {
      "id": "hughson2018heart",
      "title": "Heart in space: effect of the extraterrestrial environment on the cardiovascular system",
      "authors": ["Hughson RL", "Helm A", "Durante M"],
      "year": 2018,
      "publisher": "Nature Reviews Cardiology",
      "doi": "10.1038/nrcardio.2017.157",
      "url": "https://doi.org/10.1038/nrcardio.2017.157",
      "document_type": "review",
      "topics": ["spaceflight_cardiovascular", "radiation_health"],
      "key_findings": ["..."],
      "limitations": ["..."],
      "supports_features": ["baseline_engine", "alert_engine", "assistant_rag"],
      "access": "open_access | abstract_only | paywalled | public_domain",
      "license": "CC-BY-4.0 | US-Gov-public-domain | publisher | unknown",
      "download_url": null,
      "verification_status": "verified | unverified",
      "verified_by": "web search 2026-12-09 (publisher page / PubMed)",
      "notes_file": "knowledge_base/documents/notes/hughson2018heart.md"
    }
  ]
}
```

Rules: `download_url` is set ONLY for documents that are legally downloadable and
processable (public-domain NASA reports, CC-licensed open-access articles, vendor
datasheets freely published by the manufacturer). `verification_status:"verified"` only
if the title/authors/year/DOI were confirmed against a publisher, PubMed, NASA NTRS or DOI
resolver page during this project.

`supports_features` vocabulary: `baseline_engine`, `alert_engine`, `signal_quality`,
`motion_artefacts`, `activity_classification`, `fall_detection`, `temperature_monitoring`,
`spo2_estimation`, `hr_estimation`, `validation_protocol`, `sos_system`, `reminders`,
`assistant_rag`, `rl_research`, `power_management`, `sleep_analysis`.

## 2. Curated note files `knowledge_base/documents/notes/<id>.md`

```markdown
---
source_id: hughson2018heart
title: "Heart in space: ..."
authors: ["Hughson RL", "Helm A", "Durante M"]
year: 2018
publisher: Nature Reviews Cardiology
doi: 10.1038/nrcardio.2017.157
url: https://doi.org/10.1038/nrcardio.2017.157
document_type: curated_summary
topics: [spaceflight_cardiovascular, radiation_health]
verification_status: verified
---
# Summary
# Key findings
# Relevance to HW-2
# Limitations
```
Notes are the team's own summaries of the source (no copied full text). The RAG layer cites
the ORIGINAL source metadata, flagged `via curated summary`.

## 3. `protocol/test_vectors/alert_engine_vectors.json`

```json
{
  "version": 1,
  "generated_by": "backend/app/alerts/generate_vectors.py",
  "cases": [
    {
      "name": "hr_sustained_amber",
      "monitoring": true,
      "safety_net": { "...": "PROTOCOL.md §6.10 format; omit for defaults" },
      "baseline": { "hr": {"rest": {"center": 64, "scale": 4, "n": 500}, "light": null, "active": null},
                    "spo2": {"rest": {"center": 97.5, "scale": 0.8, "n": 500}},
                    "temp": {"rest": {"center": 33.5, "scale": 0.3, "n": 500}} },
      "segments": [
        {"duration_s": 120, "activity": "REST",
         "hr": {"v": 66, "q": "GOOD"}, "spo2": {"v": 97, "q": "GOOD"}, "temp": {"v": 33.4, "q": "GOOD"}}
      ],
      "checkpoints": [ {"t": 119, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"} ],
      "events": [ {"t": 179, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"} ]
    }
  ]
}
```
Ticks are `t = 0, 1, 2, …` (1 s) concatenated across segments; `"v": null` means no value.
`events` must match exactly (same `t`, `metric`, `kind`, `level`; `rule` compared when present).
System events use `"metric": "system"`.
