# HW-2 System Architecture

**Project:** HW-2 — Astronaut Vitals Wearable  
**Classification:** Aerospace Biomedical Research & Engineering Prototype (*not a certified clinical medical device*)

---

## 1. Architectural Principles

Long-duration crewed missions beyond Low Earth Orbit (LEO)—such as lunar surface operations and Mars transit—impose communication delays of up to 22 minutes one-way, intermittent link blackouts, and strict mass, power, and compute constraints. The HW-2 Astronaut Vitals Wearable ecosystem is engineered around six non-negotiable architectural invariants:

1. **Critical-Path Autonomy:** Sensor acquisition, signal-quality gating, personal baseline comparison, tiered alert generation (`GREEN` / `AMBER` / `RED` / `UNRELIABLE`), TFT display rendering, and SOS activation execute 100% locally on the ESP32 wearable. Neither internet access, nor the base computer, nor Ollama is ever in the critical monitoring or emergency detection path.
2. **Local-First, Offline-Tolerant Synchronization:** Every safety-critical event (SOS, caution/warning alerts, monitoring session boundaries, reminder actions, and historical vitals batches) is persisted to flash (`LittleFS` on the watch, `IndexedDB` on the mobile client, `PostgreSQL` / `SQLite` on the base station) before network transmission and drained via application-level acknowledgements (`down/ack`) with global idempotency keys.
3. **Strict Separation of Sensor Facts and AI Knowledge:** The local AI assistant (Ollama + Qdrant RAG) accesses astronaut telemetry exclusively through a typed, read-only `AssistantDataProvider` contract (`ai/interfaces.py`). Numbers reported about an astronaut are deterministically bound to provenance-tagged `DataFact` records and post-checked against hallucination; biomedical literature answers are grounded in verified aerospace research chunks with explicit citations.
4. **Distinction Between Unreliable and Normal Readings:** Optical contact loss, low peripheral perfusion, motion artefacts, sensor disconnection, and stale timestamps transition the affected metric to an explicit `UNRELIABLE` state—never `GREEN`—and are excluded from personal baseline learning and historical statistical aggregations.
5. **Individualized, Supervised Baselines:** Alerting combines configurable safety-net boundaries with activity-conditioned personal baselines (`median` and `1.4826 × MAD` robust standard deviation) versioned and gated by Mission Medical Officer review.
6. **Transport Independence:** Firmware and clients communicate using versioned JSON envelopes (`protocol/PROTOCOL.md`) carried over MQTT 3.1.1 (primary real-time telemetry), HTTP REST (batch/fallback and audio streaming), or future BLE GATT framing without altering sensor or domain logic.

---

## 2. Four-Tier Subsystem Decomposition

```mermaid
flowchart TB
    subgraph WEARABLE["Tier 1: Astronaut Wearable (ESP32 DevKit V1)"]
        SENS["Physiological & Motion Sensors<br/>MAX30102 · MAX30205 · MPU6050 · DS3231"]
        CORE["On-Device Signal & Alert Core<br/>Quality Gating · Robust-Z · Persistence"]
        UI["SPI Aerospace Touchscreen UI<br/>ILI9341 320x240 · XPT2046 · 9 Pages"]
        SOS_HW["SOS & Reminder Controllers<br/>GPIO13 Hold-to-Arm · RTC Scheduler"]
        AUDIO_HW["Half-Duplex Voice I/O<br/>I2S/ADC Mic · LEDC PWM · PAM8403"]
        FS["Persistent Local Store<br/>LittleFS Outbox & Ring · NVS Config"]
        XPORT["Transport Abstraction<br/>Wi-Fi MQTT · HTTP Fallback · BLE Stub"]

        SENS --> CORE
        CORE --> UI
        CORE --> SOS_HW
        CORE --> FS
        SOS_HW --> FS
        UI --> AUDIO_HW
        FS <--> XPORT
    end

    subgraph BASE["Tier 2: Base Station / Habitat Server"]
        BROKER["Eclipse Mosquitto Broker<br/>Per-Device ACLs · LWT"]
        API["FastAPI Backend & Ingestion Engine<br/>RBAC · Deduplication · WebSocket Hub"]
        DB[("PostgreSQL 16 / SQLite Fallback<br/>16+ Structured Tables")]
        BL["Personal Baseline & CUSUM Engine<br/>60s Epochs · MAD · Medical Review"]
        ORCH["AI Orchestrator & Fact Guard<br/>Intent Router · Provenance Verification"]
        RAG["RAG & Qdrant Vector Store<br/>Aerospace Research · Protocol Gate"]
        LLM["Local Ollama Server<br/>qwen2.5 (GPU-Accelerated)"]
        SPEECH["Local Speech Pipeline<br/>faster-whisper STT · Piper TTS"]

        BROKER <--> API
        API <--> DB
        DB <--> BL
        BL --> API
        API <--> ORCH
        ORCH <--> RAG
        ORCH <--> LLM
        API <--> SPEECH
    end

    subgraph CLIENTS["Tier 3: Crew & Mission Control Clients"]
        DASH["Mission Control Web Dashboard<br/>React + TypeScript · Multi-Astronaut"]
        MOB["Astronaut Mobile Application<br/>Android-First PWA + Capacitor · Offline Sync"]
    end

    subgraph RESEARCH["Tier 4: Verified Knowledge Base"]
        KB["Curated Research Notes & Open PDFs<br/>research_sources.json · Approved Protocols"]
        ING["Ingestion Pipeline<br/>scripts/ingest_research.py"]
        KB --> ING --> RAG
    end

    XPORT <-->|"MQTT / Wi-Fi LAN"| BROKER
    XPORT <-->|"HTTP Fallback & Audio"| API
    AUDIO_HW <-->|"PCM16 Up / u8_16k WAV Down"| API
    API <-->|"REST + WebSocket"| DASH
    API <-->|"REST + WebSocket + Sync"| MOB
```

---

## 3. Critical Monitoring Path vs. AI Advisory Path

To guarantee deterministic emergency response regardless of base-computer load or network outages, the system enforces a hard firewall between the **Critical Monitoring Path** and the **AI Advisory Path**:

| Property | Critical Monitoring Path | AI Advisory Path |
|---|---|---|
| **Execution Host** | ESP32 Core 1 (`SensorTask` → `AlertEngine` → `UITask` / `SOSTask`) | Base Computer (`FastAPI` → `Orchestrator` → `Qdrant` / `Ollama`) |
| **Network Dependency** | Zero (100% offline-capable) | Local LAN (Wi-Fi to base computer; zero internet required) |
| **Determinism** | Hard real-time bounded C++17 state machine | Deterministic template for sensor data; bounded-timeout LLM for research |
| **Authority** | Raises `GREEN`/`AMBER`/`RED`/`UNRELIABLE` states and triggers SOS | Read-only advisory; **cannot** modify thresholds, suppress alerts, or cancel SOS |
| **Failure Mode** | Sensor fault immediately surfaces as `DISCONNECTED` / `UNRELIABLE` | Timeout (30 s on watch) displays clear advisory error while vitals monitoring continues unaffected |

---

## 4. End-to-End State Consistency & Idempotency

Because a wearable, mobile tablet, and mission-control workstation can operate across intermittent habitat links, HW-2 avoids distributed clock/sequence corruption using **origin-generated immutable identifiers** (`protocol/PROTOCOL.md` §1):

* **Telemetry Messages (`msg_id`):** `{device_id}:{boot_id}:{seq}` uniquely identifies every uplink packet across reboots (`boot_id` is a 32-bit hardware RNG nonce generated per boot).
* **Readings (`(device_id, ts_utc)`):** Live 1 Hz packets (`vitals/live`) and backfilled offline batches (`vitals/history`) converge on the same composite unique constraint in `sensor_readings`, allowing overlap without double-counting.
* **Emergency SOS (`event_id`):** `SOS-{origin_id}-{YYYYMMDDTHHMMSSZ}-{rand4}` persists in the watch's `LittleFS` outbox (retried every 5 s) or mobile `IndexedDB` outbox until acknowledged in `down/ack` or `/sync/push`. Post-transmission cancellation transitions status to `cancel_requested` and requires explicit Mission Control resolution.
* **Reminders (`reminder_id`, `event_id`):** UUIDv4 identifiers allow offline creation, completion, snoozing, and dismissal on the watch, mobile app, or dashboard with conflict-free server convergence.

---

## 5. Deployment Topologies

1. **Habitat / Production LAN (`docker-compose.yml`):** Mosquitto, PostgreSQL 16, Qdrant, FastAPI backend, Nginx-served Mission Control Dashboard, and Mobile PWA container stack communicating with host GPU-accelerated Ollama (`host.docker.internal:11434`).
2. **Standalone / Field Laptop Mode (Zero-Docker):** FastAPI running directly on Python 3.12 with SQLite (`data/hw2.db`), embedded local Qdrant (`data/qdrant`), local Ollama, and HTTP telemetry transport (`/api/v1/device/telemetry`), enabling full offline testing and operation on any single workstation.
