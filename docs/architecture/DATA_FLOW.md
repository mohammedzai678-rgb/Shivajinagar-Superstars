# HW-2 Data Flow Architecture

**Normative References:** [PROTOCOL.md](file:///c:/Users/moham/Desktop/starforge/protocol/PROTOCOL.md) · [API_CONTRACT.md](file:///c:/Users/moham/Desktop/starforge/protocol/API_CONTRACT.md) · [ALERT_ENGINE_SPEC.md](file:///c:/Users/moham/Desktop/starforge/protocol/ALERT_ENGINE_SPEC.md)

---

## 1. End-to-End Telemetry & Alert Pipeline

```mermaid
flowchart LR
    subgraph WATCH["ESP32 Wearable"]
        RAW["Raw Sensor Samples<br/>PPG 100Hz · IMU 50Hz · Temp 1Hz"]
        QC["DSP & Quality Classifier<br/>Contact · PI · Motion · Stale"]
        AGG["1 Hz Frame + RTC Timestamp<br/>(ts_utc, ts_ms, time_src)"]
        ENG["On-Device Alert Engine<br/>Baseline Z + Safety-Net + Timers"]
        TFT["TFT UI Update<br/>Dirty-Rect Redraw"]
        RING["LittleFS History Ring<br/>+ Reliable Outbox"]
    end

    subgraph GATEWAY["Base Station Ingestion"]
        IN["MQTT Broker / HTTP Endpoint"]
        DEDUP["Envelope Validator & Deduplicator<br/>msg_id · event_id · (device_id, ts_utc)"]
        WS["WebSocket Hub (/api/v1/ws)<br/>Immediate Live Push"]
        BATCH["Write Coordinator<br/>Immediate Alerts/SOS · Batched Readings"]
        PG[("PostgreSQL / SQLite")]
    end

    RAW --> QC --> AGG --> ENG
    ENG --> TFT
    ENG --> RING
    AGG -->|"vitals/live (1 Hz)"| IN
    RING -->|"alerts/* · vitals/history"| IN
    IN --> DEDUP
    DEDUP -->|"down/ack"| RING
    DEDUP --> WS
    DEDUP --> BATCH --> PG
```

### Step-by-Step Lifecycle of a Monitoring Session
1. **Session Start:** Pressing `START MONITORING` on the watch generates `session_id = SES-{device_id}-{YYYYMMDDTHHMMSSZ}`, probes all sensors on `I2C-A` and `I2C-B`, logs `session.event (action="start")` to the reliable outbox, and transitions `SensorTask` to active sampling.
2. **Sub-Second Acquisition & Quality Tagging:**
   * `MAX30102` FIFO is drained at 100 Hz; DC removal, bandpass filtering, adaptive peak detection, and ratio-of-ratios yield HR, uncalibrated SpO2, and Perfusion Index (`PI`), tagged with `Quality` (`WARMUP`, `NO_CONTACT`, `LOW_PERFUSION`, `MOTION`, `IRREGULAR`, `SATURATED`, `DISCONNECTED`, or `GOOD`).
   * `MPU6050` samples 3-axis acceleration and angular rate at 50 Hz, estimating dynamic ENMO (`mg`), gyro activity, orientation, impact spikes (`≥ 3.0 g`), and stillness duration.
   * `MAX30205` samples wrist **skin** temperature at 1 Hz with physical plausibility and contact rate checks.
3. **1 Hz Alert Engine Tick:** At `dt = 1 s`, `AlertEngine` evaluates each metric against the cached approved personal baseline (`down/baseline`) for the active motion group (`rest`, `light`, `active`) and safety-net boundaries (`down/config`), updating persistence/hysteresis counters and emitting episode transitions (`raised`, `escalated`, `deescalated`, `resolved`).
4. **Immediate Display & Local Persistence:** `UITask` renders the updated values and colour-coded states (`UNRELIABLE` rendered grey/amber-striped, never green). Reliable events are fsynced to `LittleFS` before transmission.
5. **Ingestion, Broadcast & Storage:** Base station validates device credentials, re-derives `astronaut_id` from server assignment, fans out live frames to WebSocket subscribers immediately, writes alerts/SOS synchronously, batches `sensor_readings`, and returns `down/ack`.
6. **Session Stop:** Pressing `STOP MONITORING` records `session.event (action="stop", samples=N)`, flushes remaining history batches, and returns optical LEDs to standby duty-cycling.

---

## 2. Emergency SOS Data Flow (Offline-Resilient)

```mermaid
sequenceDiagram
    participant Ast as Astronaut (Watch / Mobile)
    participant Local as Local Flash / IndexedDB Outbox
    participant Base as FastAPI + PostgreSQL
    participant MC as Mission Control Dashboard

    Ast->>Ast: Hold SOS 3 s -> 5 s Visible Countdown (Cancelable)
    Note over Ast: Countdown completes -> Generate immutable event_id
    Ast->>Local: Persist sos.event (vitals snapshot + motion + UTC time)
    loop Every 5 s until down/ack received
        Local->>Base: Publish emergency/sos (or POST /api/v1/sos)
    end
    Base->>Base: Idempotent Insert (status = "received") + Audit Log
    Base-->>Local: down/ack (removes outbox retry; SOS log retained)
    Base-->>MC: WebSocket Push + Audible/Visual Emergency Banner
    MC->>Base: Operator POST /sos/{event_id}/acknowledge
    Base-->>Ast: down/sos (status = "acknowledged", operator + note)
    opt Post-Transmission Cancel Request by Astronaut
        Ast->>Base: sos.event (status = "cancel_requested")
        Note over Base,MC: Never auto-closed! Flagged for operator confirmation
    end
    MC->>Base: Operator POST /sos/{event_id}/resolve (mandatory note)
    Base-->>Ast: down/sos (status = "resolved")
```

---

## 3. Bidirectional Reminder Synchronization Flow

Reminders (`medication`, `hydration`, `exercise`, `health_check`, `sleep`, `mission_task`, `custom`) can originate on the **watch**, **mobile app**, or **Mission Control dashboard**:

1. **Creation / Action:** Any origin creates a reminder with a client-generated `reminder_id` (UUIDv4) or applies an action (`fired`, `snoozed`, `completed`, `dismissed`, `cancelled`) with a unique `event_id` (UUIDv4) scheduled against `DS3231` UTC time on the watch or local clock on mobile.
2. **Offline Operation:** The watch fires due reminders locally from its `DS3231` RTC schedule even during complete Wi-Fi blackout; user actions accumulate in `LittleFS` outbox (`reminders/events`). Mobile actions accumulate in `IndexedDB` (`sync/push`).
3. **Convergence:** On reconnect, the backend deduplicates `reminder_id` and `event_id`, resolves metadata edits via `updated_at` last-writer-wins, broadcasts updates over WebSockets, and pushes an authoritative `down/reminders` (`reminders.snapshot`) to the watch.

---

## 4. Personal Baseline Learning & Approval Flow

```mermaid
flowchart LR
    READ[("sensor_readings<br/>(GOOD quality only)")] --> EPOCH["60-s Activity-Pure Epoching<br/>(>=45/60 GOOD, >=80% uniform activity)"]
    EPOCH --> EXCL["Outlier & Episode Filter<br/>Exclude active alerts, SOS,<br/>simulator data, |mod-z| > 3.5"]
    EXCL --> STAT["Robust Estimator<br/>center = median<br/>scale = 1.4826 * MAD<br/>p05, p95, EWMA, confidence"]
    STAT --> VER["Create baseline_versions Row<br/>Compute Delta vs Current Approved"]
    VER --> GATE{"First Provisional OR<br/>Small Shift (< 1.0 scale)?"}
    GATE -->|"Yes"| AUTO["Auto-Approve & Audit Log"]
    GATE -->|"No (>= 1.0 scale shift<br/>or status transition)"| MED["Pending Medical Officer Review<br/>(Dashboard Approve / Reject)"]
    AUTO --> PUSH["Publish Retained down/baseline<br/>to Watch & WebSocket"]
    MED -->|"Approved"| PUSH
```

---

## 5. Voice & Typed AI Assistant Data Flow

* **Typed on Watch:** Watch on-screen keyboard → `assistant/requests` (`mode="typed"`) → Backend Intent Router → `AssistantDataProvider` (for personal vitals/history/reminders/sensor faults) **or** Qdrant + Ollama (for aerospace biomedical research / approved operational protocols) → ≤ 480-character concise answer via `down/assistant` (+ optional `audio_url` played when astronaut taps *Read Aloud*).
* **Push-to-Talk Voice on Watch:** Microphone (`16 kHz`, 16-bit mono PCM with energy VAD) → chunked `POST /api/v1/assistant/voice` → local `faster-whisper` STT → AI Orchestrator → local `Piper` TTS → cached `u8_16k` WAV streamed back to watch LEDC PWM → `PAM8403` → speaker. Zero audio leaves the local network.
