# HW-2 Backend API Documentation

**Base URL:** `http://<base-station-host>:8000/api/v1`  
**Interactive OpenAPI Spec:** `http://localhost:8000/docs` (`/openapi.json`)  
**Normative Contract:** [API_CONTRACT.md](file:///c:/Users/moham/Desktop/starforge/protocol/API_CONTRACT.md)

---

## 1. Error Envelope & Content Conventions

All endpoints accept and emit UTF-8 JSON (`application/json`) unless explicitly streaming CSV, PDF, WAV, or raw PCM16 audio. Timestamps are ISO-8601 UTC ending in `Z` (`YYYY-MM-DDTHH:MM:SS.mmmZ`).

Every error response uses a uniform machine-parseable envelope:
```json
{
  "detail": "Astronaut AST-001 has not opted in to share AI history (share_ai_history=false).",
  "code": "ai_history_private"
}
```

---

## 2. Authentication Schemes

| Scheme | Header / Parameter | Principal | Lifetime & Storage |
|---|---|---|---|
| **User Bearer JWT** | `Authorization: Bearer <access_jwt>` | `astronaut`, `operator`, `medical_officer`, `admin` | `15 min` HS256 JWT; refreshed via `7-day` single-use rotating token stored SHA-256-hashed in `auth_sessions` |
| **Wearable Device Token** | `Authorization: Device <device_id>:<token>` | ESP32 wearable / simulator | 256-bit random token issued once at registration; stored SHA-256-hashed in `devices.token_hash` |
| **WebSocket Stream** | `ws://<host>:8000/api/v1/ws?token=<access_jwt>` | Authenticated user | Scoped server-side: `astronaut` receives own events only; Mission Control roles receive fleet events |

---

## 3. Complete Endpoint Reference

### 3.1 Authentication (`/api/v1/auth`)
* `POST /auth/login` — `{username, password}` → `{access_token, refresh_token, token_type, expires_in, user}`. Rate-limited to `5` failed attempts per `300 s` (`HTTP 429 login_rate_limited`).
* `POST /auth/refresh` — `{refresh_token}` → rotates refresh session atomically and issues new token pair; replaying an already-rotated token returns `HTTP 401`.
* `POST /auth/logout` — `{refresh_token}` → revokes session (`HTTP 204`).
* `GET /auth/me` — returns active user profile and role.
* `POST /auth/change-password` — `{current_password, new_password}` (`≥ 10` characters).
* `POST /auth/recovery/issue` *(admin)* — `{user_id}` → issues 30-minute one-time `{reset_token, expires_at}`.
* `POST /auth/recovery/reset` — `{username, reset_token, new_password}` → resets password and revokes active sessions.

### 3.2 Users, Astronauts & Wearable Devices
* `GET /users`, `POST /users`, `PATCH /users/{user_id}` *(admin)* — manage user accounts and role assignments.
* `GET /astronauts`, `POST /astronauts` *(admin)*, `GET /astronauts/{astronaut_id}`, `PATCH /astronauts/{astronaut_id}` *(admin/medical, or astronaut toggling own `share_ai_history`)*.
* `GET /devices` — lists wearables with `online`, `monitoring`, `last_seen_at`, `battery_pct`, `rssi`, `sensors`, `outbox_depth`, and `baseline_version`.
* `POST /devices` *(admin)* — `{device_id: "HW2-<12HEX>", label}` → returns `{device, device_token}` (**plaintext token returned once**).
* `POST /devices/{device_id}/assign` *(admin)* — `{astronaut_id | null}` → enforces 1-to-1 assignment and publishes retained `down/config` + `down/baseline`.
* `POST /devices/{device_id}/rotate-token` *(admin)* — issues replacement `device_token`.
* `GET /devices/{device_id}/health?hours=24` — returns `device_health` telemetry series.

### 3.3 Wearable HTTP Transport (`/api/v1/device/*`)
* `POST /device/telemetry` — accepts single protocol envelope or `{"messages": [envelope, ...]}` and returns `{"msg_ids": [...], "event_ids": [...], "duplicates": [...]}` identical to MQTT `down/ack`.
* `GET /device/sync` — returns `{config, baseline, reminders, time: {utc}}` for initial boot / HTTP fallback polling.
* `POST /device/assistant` — `{request_id, text, mode, want_audio}` → synchronous `≤ 480`-char watch answer + compact citations + optional `audio_url`.

### 3.4 Vitals, Sessions & Personal Baselines
* `GET /astronauts/{id}/vitals/latest` — latest reading with per-metric `Quality`, `age_s`, `simulated` flag, and `site: "skin"`.
* `GET /astronauts/{id}/vitals?from=&to=&bucket=auto|raw|1m|5m|15m|1h` — bucketed time-series aggregating **`GOOD`-quality readings only** (`hr`, `hr_min`, `hr_max`, `spo2`, `temp`, `enmo_mg`, `n`, `n_good`, `quality_ratio`). Empty intervals are omitted rather than interpolated.
* `GET /astronauts/{id}/sessions?limit=50` — `START MONITORING` / `STOP MONITORING` session records.
* `GET /astronauts/{id}/baseline` & `GET /astronauts/{id}/baseline/versions` — current approved baseline, pending candidate diff, training duration, valid epoch count, and confidence score.
* `POST /astronauts/{id}/baseline/recompute` *(medical_officer / admin)* — triggers 60-second epoch robust baseline computation.
* `POST /baseline-versions/{version_id}/review` *(medical_officer only)* — `{decision: "approve" | "reject", note}`; approval publishes retained `down/baseline` to the wearable.

### 3.5 Tiered Alerts, Emergency SOS, Reminders & Crew Messaging
* `GET /alerts?astronaut_id=&status=&level=&since=&limit=` — episode-grouped alert history.
* `POST /alerts/{alert_id}/acknowledge` *(operator+)* and `POST /alerts/{alert_id}/review` *(medical_officer+)*.
* `GET /sos`, `GET /sos/{event_id}`, `POST /sos` *(astronaut, idempotent client `event_id`)*, `POST /sos/{event_id}/acknowledge` *(operator+)*, `POST /sos/{event_id}/resolve` *(operator+, mandatory non-blank `note`)*, `POST /sos/{event_id}/cancel-request` *(astronaut; marks `cancel_requested=true` without auto-closing)*.
* `GET /reminders`, `POST /reminders` *(idempotent `reminder_id`)*, `PATCH /reminders/{id}`, `POST /reminders/{id}/events` *(idempotent `event_id`; pushes `down/reminders` snapshot)*, `GET /reminders/{id}/events`.
* `POST /astronauts/{id}/messages` *(operator+)* & `GET /astronauts/{id}/messages` — Mission Control → watch text messaging (`down/message`).

### 3.6 Local AI Assistant, Offline Sync, Overview, Reports & Audit
* `POST /assistant/ask` — `{question, astronaut_id?, speak?, channel?}` → provenance-tagged `data_facts`, verified research `sources`, `latency_ms`, `audio_url`, and medical disclaimer.
* `POST /assistant/voice` — `multipart/form-data` WAV or chunked `audio/L16;rate=16000` PCM → local STT + AI answer + optional local Piper TTS.
* `GET /assistant/audio/{audio_id}.wav?fmt=pcm16|u8_16k` — serves synthesized speech (`u8_16k` tailored for ESP32 LEDC PWM).
* `GET /assistant/history?astronaut_id=&limit=` — enforces `share_ai_history` privacy gate.
* `GET /dashboard/overview` — single-call Mission Control fleet matrix.
* `GET /sync/changes?since=` & `POST /sync/push` — offline mobile synchronization endpoints.
* `GET /reports/astronauts/{id}/vitals.csv` & `GET /reports/astronauts/{id}/summary.pdf` — exportable telemetry & summary reports.
* `GET /audit-logs` *(admin)* & `GET /health` *(unauthenticated health probe)*.
