# HW-2 Database Schema & Time-Series Storage Architecture

**Primary Production Engine:** PostgreSQL 16 (`backend/app/database/schema_postgres.sql`)  
**Offline Single-Node Fallback:** SQLite 3 WAL Mode (`data/hw2.db`, identical SQLAlchemy 2.0 ORM entities in `backend/app/models/entities.py`)

---

## 1. Entity-Relationship Overview

```mermaid
erDiagram
    ASTRONAUTS ||--o| USERS : "linked account"
    ASTRONAUTS ||--o| DEVICES : "1-to-1 assigned"
    ASTRONAUTS ||--o{ MONITORING_SESSIONS : "records"
    ASTRONAUTS ||--o{ SENSOR_READINGS : "1 Hz structured vitals"
    ASTRONAUTS ||--o| PERSONAL_BASELINES : "active pointer"
    ASTRONAUTS ||--o{ BASELINE_VERSIONS : "versioned history"
    ASTRONAUTS ||--o{ ALERTS : "episode state"
    ASTRONAUTS ||--o{ SOS_EVENTS : "emergencies"
    ASTRONAUTS ||--o{ REMINDERS : "schedules"
    REMINDERS ||--o{ REMINDER_EVENTS : "action log"
    ASTRONAUTS ||--o{ CREW_MESSAGES : "mission comms"
    ASTRONAUTS ||--o{ AI_CONVERSATIONS : "privacy-gated Q&A"
    DEVICES ||--o{ DEVICE_HEALTH : "30s heartbeats"
    USERS ||--o{ AUTH_SESSIONS : "rotating refresh"
    RESEARCH_DOCUMENTS ||--o{ KNOWLEDGE_CHUNKS : "RAG mirror"
```

---

## 2. Structured Table Catalogue (20 Tables)

| # | Table | Primary Key | Purpose & Key Constraints |
|---|---|---|---|
| 1 | `astronauts` | `astronaut_id` (`AST-001`) | Crew profile, mission, timezone offset, `share_ai_history` privacy flag, custom safety-net JSON, `reminder_version`. |
| 2 | `users` | `id` | Login accounts (`astronaut`, `operator`, `medical_officer`, `admin`), bcrypt hash, rate-limit counters, one-time recovery token hash. |
| 3 | `auth_sessions` | `id` | SHA-256 refresh token hashes, expiry, revocation timestamp, rotation chain (`replaced_by_hash`). |
| 4 | `devices` | `device_id` (`HW2-<12HEX>`) | Registered wearables, SHA-256 device token hash, assigned `astronaut_id`, live status, measured watch-pack battery and validity, sensor health map, `comm_lost_alert_id`. |
| 5 | `monitoring_sessions` | `session_id` | `START MONITORING` / `STOP MONITORING` boundaries, sensor self-test map, sample counts. |
| 6 | `sensor_readings` | `id` (`BIGINT`) | Structured 1 Hz physiological & inertial measurements (`hr_v/q/state/z`, `spo2_v/q/state/z/calibrated`, `temp_v/q/state/z/site`, `activity`, `enmo_mg`, `gyro_dps`, `overall`, `source`, `time_src`, `time_valid`, `sync_status`). **Never** stored as unstructured AI text. |
| 7 | `personal_baselines` | `astronaut_id` | Pointers to `current_version_id` (approved) and `candidate_version_id` (pending review), training duration, confidence, CUSUM state. |
| 8 | `baseline_versions` | `id` | Immutable versioned median/MAD/percentile/EWMA parameters per `(metric, activity_group)`, delta diff, `review_status`, medical reviewer note. |
| 9 | `alerts` | `alert_id` | Episode-based alert rows (`GREEN`→`AMBER`/`RED`→`GREEN`) with full transition timeline (`events_history_json`), operator ACK, and medical classification (`true_positive` / `false_positive` / `artefact`). |
| 10 | `sos_events` | `event_id` | Emergency activations with vitals/motion snapshot, trigger source, `cancel_requested` flag, operator ACK/resolution notes, and immutable `status_history_json`. |
| 11 | `reminders` | `reminder_id` (UUID) | Scheduled crew reminders across all 7 categories with `daily` / `interval` recurrence and `updated_at` LWW watermark. |
| 12 | `reminder_events` | `event_id` (UUID) | Idempotent log of `created`, `fired`, `snoozed`, `completed`, `dismissed`, `cancelled` transitions. |
| 13 | `crew_messages` | `message_id` (UUID) | Text dispatches from Mission Control to an astronaut's wearable and mobile app. |
| 14 | `ai_conversations` | `id` | Typed/voice questions, STT transcript, provenance `data_facts_json`, cited `sources_json`, model, latency breakdown, synthesized `audio_id`. |
| 15 | `device_health` | `id` (`BIGINT`) | Time-series hardware telemetry (`heap_free`, `uptime_s`, `rssi`, `battery_mv`, per-sensor `OK`/`MISSING`/`ERROR`, `outbox_depth`). |
| 16 | `mission_logs` | `id` | Operational timeline entries automatically generated on `RED` alerts, SOS triggers, and medical baseline reviews. |
| 17 | `audit_logs` | `id` (`BIGINT`) | Append-only security & administrative audit trail (`actor`, `actor_role`, `action`, `target_type`, `target_id`, `ip_address`, `details_json`). |
| 18 | `research_documents` | `source_id` | Relational mirror of verified bibliography items ingested into Qdrant (`doi`, `authors_json`, `verification_status`, `license`). |
| 19 | `knowledge_chunks` | `chunk_id` | Relational mirror of chunk text, page numbers, and token estimates linked to `research_documents`. |
| 20 | `ingest_dedup` | `dedup_key` | High-speed idempotency registry for `msg_id` and `event_id` deduplication across MQTT/HTTP retries. |

---

## 3. Time-Series Indexing & Deduplication Strategy

At 1 Hz continuous monitoring, a single wearable produces `86,400` rows/day (`~2.6M` rows/month). `schema_postgres.sql` optimizes write throughput and historical range queries (`1h` / `6h` / `24h` / `7d` / custom) via:

1. **Composite Range Index:** `ix_sensor_readings_astronaut_ts ON sensor_readings (astronaut_id, ts_utc DESC)` satisfies astronaut time-window queries via a single index range scan.
2. **Idempotent Overlap Constraint:** `uq_sensor_readings_device_ts UNIQUE (device_id, ts_utc)` guarantees that overlapping `vitals/live` packets and offline-backfilled `vitals/history` batches merge cleanly (`ON CONFLICT DO NOTHING` / pre-check) without duplicate timestamps.
3. **PostgreSQL BRIN Index:** `schema_postgres.sql` defines a Block Range Index (`USING BRIN (ts_utc)`) on `sensor_readings` and `device_health` for multi-month missions where arrival order strongly correlates with `ts_utc`.
4. **Quality-Gated Downsampling:** Bucketed queries (`/vitals?bucket=auto`) compute `min`, `max`, and `mean` exclusively over rows with `*_q == 'GOOD'`, while returning `n` and `n_good` (`quality_ratio = n_good / n`) so degraded sensor windows remain visible without corrupting physiological trends.
