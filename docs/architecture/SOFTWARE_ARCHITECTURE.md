# HW-2 Software Architecture

---

## 1. Repository & Module Organization

The software stack is organized as a modular monorepo with explicit interface contracts (`protocol/` and `ai/interfaces.py`) decoupling firmware, backend, AI/RAG, and client applications:

```text
starforge/
├── protocol/                 # Normative wire, REST/WS, alert-engine, and schema contracts
│   ├── PROTOCOL.md
│   ├── API_CONTRACT.md
│   ├── ALERT_ENGINE_SPEC.md
│   ├── DATA_FORMATS.md
│   └── test_vectors/         # Cross-language JSON vectors verified by C++ & Python
├── firmware/                 # ESP32 C++17 / FreeRTOS wearable firmware (PlatformIO)
│   ├── include/              # Pin map, task configs, driver & UI headers
│   ├── lib/hw2_core/         # Pure C++17 portable DSP, quality, alert, SOS, reminder core
│   ├── src/                  # Hardware drivers, FreeRTOS tasks, 9-page TFT UI, transports
│   └── test/                 # Host-executable unit & vector conformance tests
├── backend/                  # FastAPI + SQLAlchemy 2 + MQTT Gateway + Sync + Reports
│   ├── app/
│   │   ├── api/              # Auth, vitals, alerts, SOS, reminders, assistant, sync, WS
│   │   ├── alerts/           # Python reference alert engine & vector generator
│   │   ├── baseline/         # Robust epoch baseline learner & CUSUM trend analyzer
│   │   ├── database/         # Engine, session management, PostgreSQL DDL
│   │   ├── models/           # 16+ ORM tables (PostgreSQL & SQLite portable)
│   │   └── services/         # Ingestion, deduplication, MQTT gateway, RBAC, PDF/CSV
│   └── tests/                # Pytest unit & integration test suite
├── ai/                       # Local Ollama + Qdrant RAG + Speech + Safe RL research
│   ├── interfaces.py         # Typed read-only AssistantDataProvider boundary
│   ├── orchestrator.py       # Intent router, deterministic data responder, fact-guard
│   ├── embeddings/           # Offline hashing, Sentence-Transformers, and Ollama embedders
│   ├── rag/                  # PDF/Markdown extractor, cleaner, chunker, retriever, citations
│   ├── vector_db/            # Embedded & server-mode Qdrant client wrapper
│   ├── speech/               # Local faster-whisper STT & Piper TTS (16 kHz PCM & u8_16k)
│   └── rl/                   # Safe offline contextual bandit for non-medical reminders
├── dashboard/                # Mission Control React 18 + Vite web app
├── mobile/                   # Astronaut React PWA + service worker + IndexedDB sync
├── knowledge_base/           # Verified aerospace research JSON, curated notes, protocols
├── scripts/                  # DB init, device provisioning, simulator, research ingestion
└── docs/                     # Complete engineering, biomedical, AI, research & test docs
```

---

## 2. Firmware Software Architecture (ESP32 / FreeRTOS)

Firmware separates **portable pure-C++17 biomedical logic** (`firmware/lib/hw2_core`) from **hardware peripherals and RTOS scheduling** (`firmware/src`):

```mermaid
flowchart TD
    ISR["GPIO13 ISR (SOS Button)<br/>& Timer Ticks"] -->|"xTaskNotifyFromISR"| SOST["SOSTask (Prio 5, Core 1)<br/>3s Hold · 5s Countdown · Persistent Queue"]
    SENS["SensorTask (Prio 4, Core 1)<br/>MAX30102 100Hz · MPU6050 50Hz · MAX30205 1Hz"] -->|"1 Hz Aggregated Frame"| ENG["hw2_core::AlertEngine<br/>Quality Gate · Robust-Z · Persistence"]
    ENG -->|"State Snapshot Queue"| UIT["UITask (Prio 3, Core 1)<br/>Exclusive SPI Owner · 9 Pages · Dirty-Rect"]
    ENG -->|"Alert / Session Events"| STOR["StorageTask (Prio 2, Core 0)<br/>LittleFS Outbox · Ring Log · NVS"]
    SOST -->|"Immediate SOS Record"| STOR
    STOR <-->|"Outbox Drain / ACK"| COMM["CommsTask (Prio 2, Core 0)<br/>ITransport: MQTT / HTTP / BLE Stub"]
    UIT -->|"PTT / Read Aloud"| AUD["AudioTask (Prio 2, Core 0)<br/>Half-Duplex I2S/ADC Capture & LEDC Playback"]
    AUD <-->|"Chunked PCM / u8_16k WAV"| COMM
```

### Key Firmware Patterns
* **Portable Core (`hw2_core`):** Zero `#include <Arduino.h>` dependencies inside `lib/hw2_core`, allowing identical signal-processing, quality-classification, SOS-countdown, reminder-scheduling, and tiered-alert algorithms to run in host unit tests and on Xtensa hardware.
* **Single-Owner SPI Discipline:** Only `UITask` touches `TFT_eSPI` and `XPT2046`, preventing bus lockups and tearing while maintaining responsive touch polling.
* **Transport Strategy (`ITransport`):** Sensor and storage tasks enqueue protocol envelopes without knowing whether `CommsTask` delivers them via `MqttTransport`, `HttpTransport`, or a future `BleTransport`.

---

## 3. Backend & Database Architecture

The FastAPI backend (`backend/app/`) implements a layered service architecture:

1. **Transport Adapters (`mqtt_gateway.py`, `api/device.py`):** Normalize incoming JSON envelopes from Mosquitto topics (`hw2/v1/devices/{id}/#`) or HTTP `POST /api/v1/device/telemetry`.
2. **Unified Ingestion & Deduplication (`services/ingestion.py`):**
   * Verifies device identity and maps `astronaut_id` authoritatively from server assignment (logging an audit event on any cached mismatch).
   * Deduplicates against `ingest_dedup` (`msg_id`), `sos_events` (`event_id`), `reminders` / `reminder_events`, and `sensor_readings` (`(device_id, ts_utc)`).
   * Immediately broadcasts live frames, alerts, and SOS transitions to authorized WebSocket clients (`/api/v1/ws`) while returning `down/ack` lists (including duplicates so device outboxes always drain).
3. **Biomedical Analytics (`baseline/`, `alerts/`):**
   * Segments `GOOD`-quality readings into 60-second activity-pure epochs, computes `median` and `1.4826 × MAD`, rejects update outliers via Iglewicz & Hoaglin modified z-score (`> 3.5`), versions baseline candidates, and gates large shifts behind `medical_officer` approval.
   * Runs a Python reference implementation of `ALERT_ENGINE_SPEC.md` verified against `protocol/test_vectors/alert_engine_vectors.json`.
4. **Security & Audit (`services/auth.py`):** Enforces 4-role RBAC (`astronaut`, `operator`, `medical_officer`, `admin`), rotating hashed refresh sessions, login rate-limiting, one-time device tokens, privacy gating on AI transcripts (`share_ai_history`), and immutable `audit_logs`.

---

## 4. AI, RAG & Speech Architecture

```mermaid
sequenceDiagram
    participant User as Watch / Mobile / Dashboard
    participant API as FastAPI (/assistant/*)
    participant Orch as AI Orchestrator
    participant Prov as AssistantDataProvider (DB)
    participant Qdrant as Qdrant Vector DB
    participant Ollama as Local Ollama LLM

    User->>API: Question (Typed or 16kHz PCM Voice)
    opt Voice Input
        API->>API: faster-whisper Local STT
    end
    API->>Orch: answer(question, astronaut_id, provider)
    Orch->>Orch: Deterministic Intent Router
    alt Personal Telemetry / Baseline / Reminder / Sensor Quality Query
        Orch->>Prov: Fetch GOOD-filtered DataFacts / SensorStatusInfo
        Prov-->>Orch: Provenance-tagged DataFacts
        Orch->>Orch: Render Deterministic Answer (+ optional LLM phrasing with Fact-Guard)
    else Spaceflight Biomedical Research Query
        Orch->>Qdrant: Hybrid Similarity Search (Top-K Verified Chunks)
        Qdrant-->>Orch: Chunks + Bibliographic Metadata
        Orch->>Ollama: Grounded Prompt (Strict [n] Citation Rules)
        Ollama-->>Orch: Cited Response (or Extractive Fallback if Offline)
    else Emergency Guidance Query
        Orch->>Qdrant: Filter approval_status == "approved" Protocols Only
        Orch-->>API: Approved Operational Steps + SOS Escalation Notice
    end
    opt Read Aloud Requested
        API->>API: Local Piper TTS -> WAV / u8_16k
    end
    API-->>User: AssistantAnswer (Facts + Sources + Latency + Disclaimer)
```

---

## 5. Client Applications Architecture

* **Mission Control Dashboard (`dashboard/`):** React 18 + Vite SPA for `operator`, `medical_officer`, and `admin` workflows. It provides a live crew matrix, alert and SOS response with required resolution notes, quality-gated vital trends, baseline review, CSV/PDF exports, device provisioning and assignment, account management, crew messaging, and recent audit activity.
* **Astronaut Mobile Application (`mobile/`):** Installable React Progressive Web App. Its service worker caches the application shell; IndexedDB stores the latest crew view and an idempotent outbox for reminder actions and SOS events. Offline SOS items are visibly marked as not yet received by Mission Control and synchronize when the app reconnects. Native Android packaging is not included in this repository yet.
