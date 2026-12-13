# HW-2 Network Architecture

---

## 1. Local-First Habitat LAN Topology

HW-2 operates over a self-contained local wireless network (habitat access point or field laptop hotspot) with **zero dependency on external internet services**.

```mermaid
flowchart TB
    subgraph WLAN["Local Habitat Wi-Fi Subnet (e.g. 192.168.50.0/24)"]
        W1["ESP32 Wearable #1<br/>HW2-24A16012AB3C"]
        W2["ESP32 Wearable #N<br/>HW2-..."]
        MOB["Astronaut Android Device<br/>PWA / Capacitor App"]
        OP["Mission Control Workstation<br/>Browser Dashboard"]
    end

    subgraph HOST["Base Station Server (192.168.50.10)"]
        MOSQ["Mosquitto MQTT Broker<br/>TCP 1883 (LAN) / TLS 8883"]
        FAST["FastAPI Application<br/>HTTP/WS 8000 (or Nginx TLS 443)"]
        PG["PostgreSQL 16<br/>127.0.0.1:5432 (Internal)"]
        QD["Qdrant Vector DB<br/>127.0.0.1:6333 (Internal)"]
        OLL["Ollama Inference Server<br/>127.0.0.1:11434 (Internal)"]
    end

    W1 <-->|"MQTT Telemetry + Control"| MOSQ
    W2 <-->|"MQTT Telemetry + Control"| MOSQ
    W1 <-->|"HTTP Audio & Fallback"| FAST
    MOB <-->|"REST + WebSocket + Sync"| FAST
    OP <-->|"REST + WebSocket"| FAST
    MOSQ <--> FAST
    FAST <--> PG
    FAST <--> QD
    FAST <--> OLL
```

### Port & Exposure Matrix

| Service | Port | Exposure | Protocol & Authentication |
|---|---|---|---|
| **Eclipse Mosquitto** | `1883` / `8883` | LAN | MQTT 3.1.1; per-device username/token + topic ACL (`hw2/v1/devices/%u/#`); optional TLS (`8883`) |
| **FastAPI Backend** | `8000` | LAN | HTTP/1.1 + WebSocket; `Bearer <JWT>` for users, `Device <id>:<token>` for wearables |
| **Mission Control UI** | `5173` (dev) / `8080` (Docker) | LAN | Static SPA + reverse proxy to `/api` |
| **Astronaut Mobile UI** | `5174` (dev) / `8081` (Docker) | LAN | PWA + service worker + Capacitor runtime |
| **PostgreSQL 16** | `5432` | Localhost / Docker internal | Scoped DB credentials (`POSTGRES_PASSWORD` in `.env`) |
| **Qdrant** | `6333` | Localhost / Docker internal | Embedded filesystem mode (`./data/qdrant`) or internal Docker network |
| **Ollama** | `11434` | Localhost only | Bound to `127.0.0.1`; never exposed directly to wearables or untrusted clients |

---

## 2. Transport Abstraction (`Wi-Fi MQTT` · `HTTP` · `BLE` Extensibility)

Firmware decouples sensor/UI logic from physical radios via an abstract `ITransport` interface (`firmware/include/transport.h`):

1. **Primary Transport — Wi-Fi + MQTT (`MqttTransport`):**
   * Lightweight persistent TCP socket (`PubSubClient`, 2048-byte packet buffer) ideal for 1 Hz `vitals/live` streaming and instant server-to-watch push (`down/sos`, `down/reminders`, `down/baseline`, `down/message`).
   * Broker Last Will & Testament (`LWT`) automatically publishes `online: false` retained on `device/status` upon unexpected radio drop.
2. **Fallback & Bulk Audio Transport — Wi-Fi + HTTP (`HttpTransport`):**
   * When MQTT is disabled or blocked, the watch posts identical JSON envelopes (`{"messages": [...]}`) to `POST /api/v1/device/telemetry` and polls `GET /api/v1/device/sync`, receiving the exact same `msg_ids`/`event_ids` ACK structure.
   * Push-to-talk PCM audio (`audio/L16;rate=16000`) and synthesized `u8_16k` WAV responses use chunked HTTP streaming to avoid head-of-line blocking on the MQTT telemetry socket.
3. **Secondary Transport Design — Bluetooth Low Energy (`BleTransport` Stub):**
   * Designed for EVA suit or phone-tethered relay when habitat Wi-Fi is out of range: a custom GATT service exposes TX/RX characteristics carrying the exact `PROTOCOL.md` JSON envelope fragmented into ≤ 512-byte ATT MTU frames using `"frag"` and `"nfrag"` envelope headers, bridged by the Astronaut Mobile App to `/api/v1/device/telemetry`.

---

## 3. MQTT Topic Namespace & Access Control

Every wearable is jailed to its own topic subtree via Mosquitto ACLs (`infra/mosquitto/config/acl.conf`):

```text
# Backend service account
user hw2-backend
topic readwrite hw2/v1/#

# Per-wearable ACL (%u = MQTT username = device_id, e.g. HW2-24A16012AB3C)
pattern readwrite hw2/v1/devices/%u/#
```

Consequently, a compromised wearable token cannot eavesdrop on another astronaut's vitals or forge downlink acknowledgements for other devices.

---

## 4. Reconnection, Heartbeats & Outage Recovery

* **Exponential Reconnect Backoff:** Both firmware (`CommsTask`) and web/mobile WebSocket clients reconnect using jittered exponential backoff (`1 s → 2 s → 4 s → … → 30 s max`), preventing broker connection storms after habitat power cycling.
* **Application-Level Reliability Over QoS 0:** Because `PubSubClient` publishes uplink messages at MQTT QoS 0, all critical uplink topics (`emergency/sos`, `alerts/*`, `device/session`, `reminders/events`, `vitals/history`) use persistent `LittleFS` outbox retries + explicit `down/ack` verification:
  * **SOS:** Retransmitted every **5 seconds** until its `event_id` is acknowledged.
  * **Alerts / Sessions / Reminders / History:** Retransmitted with `2 s → 60 s` backoff, drained **SOS-first, oldest-first** immediately after `device/sync_request` on reconnect.
* **Watchdog & Communication-Failure Alerting:** Devices publish `device/status` heartbeats every `30 s`. If the backend observes `> 90 s` of silence from a device that was actively monitoring, it marks the device `offline`, pushes a `device.status` WebSocket update, and raises an `AMBER` system alert (`rule = "communication_lost"`).
