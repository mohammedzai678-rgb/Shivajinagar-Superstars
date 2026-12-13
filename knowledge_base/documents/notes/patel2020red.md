---
source_id: patel2020red
title: "Red risks for a journey to the red planet: The highest priority human health risks for a mission to Mars"
authors: ["Patel ZS", "Brunstetter TJ", "Tarver WJ", "Whitmire AM", "Zwart SR", "Smith SM", "Huff JL"]
year: 2020
publisher: "npj Microgravity"
doi: "10.1038/s41526-020-00124-6"
url: "https://doi.org/10.1038/s41526-020-00124-6"
document_type: curated_summary
topics: [long_duration_spaceflight, space_medicine_emergency, radiation_health]
verification_status: verified
---
# Summary

Patel et al. present NASA Human Research Program's synthesis of the highest-priority ('Red') human health and performance risks for three-year round-trip Mars missions. Beyond radiation carcinogenesis/degenerative risks, SANS, behavioral/sleep threats, and nutritional degradation, the authors emphasize a defining operational shift from ISS: extreme Earth communication delays (up to 22 minutes each way) and evacuation impossibility force medical monitoring and decision support onboard the habitat.

# Key findings

- Deep-space exploration precludes real-time Mission Control telemedicine and rapid Soyuz/Crew Dragon emergency return.
- Autonomous local alerting, offline telemetry storage, and onboard medical-knowledge retrieval become mission-critical crew-autonomy capabilities.
- Behavioral fatigue, sleep loss, and cognitive overload demand low-false-alarm interfaces and proactive schedule reminders.

# Relevance to HW-2

Provides the overarching mission-architecture rationale for HW-2's **100% local, zero-cloud** design: deterministic C++ alerting directly on the ESP32 wearable independent of Wi-Fi/backend reachability, local LAN MQTT/FastAPI storage, and local offline Ollama + Qdrant RAG assistance requiring zero Earth internet connectivity.

# Limitations

Programmatic review covering macro-level NASA risk posture; wearable vital signs address acute physiological monitoring, sleep/activity hygiene, and autonomous triage cues rather than structural ocular (SANS) or deep-tissue radiation dosimetry.
