# HW-2 Offline Storage & Multi-Node Synchronization

---

## 1. Design Goal: Zero Lost Emergencies or Telemetry Across Link Blackouts

In habitat compartments, EVA airlocks, or field exercises, Wi-Fi connectivity between the ESP32 wearable, the astronaut's Android device, and the Mission Control Base Station can drop for minutes or hours. HW-2 guarantees eventual consistency and **zero duplicate SOS, alert, or reminder records** through origin-assigned idempotency keys and explicit ACK handshakes.

---

## 2. Wearable ↔ Base Station Synchronization Protocol

```mermaid
sequenceDiagram
    participant Watch as ESP32 Wearable (LittleFS Outbox)
    participant Broker as Mosquitto / HTTP Ingestion
    participant DB as Base Station DB

    Note over Watch: Wi-Fi disconnected: SOS, Alerts, Reminders,<br/>and History batches append to LittleFS outbox
    Watch->>Broker: Wi-Fi reconnects -> publish device/sync_request
    Broker->>DB: Fetch authoritative assignment, baseline, reminders, UTC
    Broker-->>Watch: down/config + down/baseline + down/reminders + down/time
    loop Drain Outbox (SOS-first, then oldest-first)
        Watch->>Broker: Publish reliable envelope (msg_id, event_id)
        Broker->>DB: Check ingest_dedup / unique keys -> insert if new
        Broker-->>Watch: down/ack {msg_ids, event_ids, duplicates}
        Watch->>Watch: Delete acked & duplicate IDs from LittleFS outbox
    end
```

### Key Invariants
1. **Persist-Before-Send:** Reliable envelopes (`sos.event`, `alert.event`, `session.event`, `reminder.event`, `vitals.history`) are written to `LittleFS` before the first publish attempt.
2. **Priority Drain Order:** Upon reconnect, active `sos.event` entries are transmitted first (and retried every `5 s`), ahead of alerts and historical vitals batches (`2 s → 60 s` exponential backoff).
3. **Duplicate-Inclusive ACKs:** If an uplink message succeeded at the database but `down/ack` was lost over Wi-Fi, the wearable's retry hits `ingest_dedup` / `sos_events` / `reminder_events` primary keys. The server returns the ID inside `down/ack.duplicates` without re-applying side effects, allowing the wearable to purge the entry cleanly.
4. **Live + History Convergence:** `sensor_readings` enforces `UNIQUE (device_id, ts_utc)`, so backfilled `vitals.history` arrays safely overlap with `vitals/live` packets without creating duplicate points on historical charts.

---

## 3. Astronaut Mobile App ↔ Base Station Synchronization

The Android-first PWA/Capacitor client (`mobile/`) maintains an offline `IndexedDB` store with two logical areas:

1. **Read Cache (`last_sync_at` watermark):** Stores latest vitals, historical series, baseline metadata, alerts, SOS history, and reminders so all screens render offline with a clear *"Offline — last synced X ago"* banner.
2. **Mutation Outbox (`/api/v1/sync/push` + `/api/v1/sync/changes`):**
   * **Client-Generated IDs:** Mobile SOS triggers mint `SOS-MOBILE-{YYYYMMDDTHHMMSSZ}-{4hex}` (`event_id`); reminders and reminder actions mint UUIDv4 `reminder_id` and `event_id` immediately while offline.
   * **Push Convergence (`POST /api/v1/sync/push`):** When connectivity returns (`navigator.onLine` + `/api/v1/health` probe), the app pushes queued reminders, reminder events, and SOS events in one batch.
     * `reminder_events` and `sos_events` deduplicate strictly by `event_id`.
     * `reminders` metadata edits merge via **Last-Writer-Wins (`updated_at` UTC comparison)**.
     * Any accepted reminder mutation increments `astronauts.reminder_version`, pushes an updated `down/reminders` snapshot to the astronaut's ESP32 wearable, and broadcasts a WebSocket `reminder` event to Mission Control.
   * **Delta Pull (`GET /api/v1/sync/changes?since=<ISO_UTC>`):** Fetches all `reminders`, `reminder_events`, `alerts`, `sos_events`, and `crew_messages` modified since the previous `server_time` watermark.
