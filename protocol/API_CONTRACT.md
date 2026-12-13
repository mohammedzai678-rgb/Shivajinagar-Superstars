# HW-2 Backend API Contract (Normative) — v1

Base URL: `http://<base-host>:8000/api/v1` (HTTPS via reverse proxy in secured deployments).
All bodies are JSON (UTF-8). Times are ISO-8601 UTC (`...Z`). Errors use
`{"detail": "<message>", "code": "<machine_code>"}` with proper HTTP status.

## 1. Authentication model

| Principal | Credential | Header |
|---|---|---|
| Human user | JWT access token (HS256, 15 min) + opaque refresh token (7 days, stored hashed, revocable) | `Authorization: Bearer <access_jwt>` |
| Wearable | Device token issued once at registration (32 random bytes, base64url), stored as SHA-256 on server | `Authorization: Device <device_id>:<device_token>` |
| WebSocket | access JWT as query param | `GET /api/v1/ws?token=<access_jwt>` |

Roles: `astronaut`, `operator` (Mission Control Operator), `medical_officer`, `admin`.

### Permission matrix

| Capability | astronaut | operator | medical_officer | admin |
|---|---|---|---|---|
| Read own vitals / alerts / SOS / reminders / baseline | ✔ | ✔ | ✔ | ✔ |
| Read ALL astronauts' data | — | ✔ | ✔ | ✔ |
| Trigger SOS (self) | ✔ | — | — | — |
| Acknowledge / resolve SOS | — | ✔ | ✔ | ✔ |
| Create/edit reminders (own) | ✔ | ✔ (any) | ✔ (any) | ✔ (any) |
| Acknowledge alerts | — | ✔ | ✔ | ✔ |
| Review alerts (classify) | — | — | ✔ | ✔ |
| Recompute / approve / reject baseline | — | — | ✔ | ✔ (recompute only; approval = medical_officer) |
| Send crew messages | — | ✔ | ✔ | ✔ |
| Read AI history of an astronaut | own | only if astronaut `share_ai_history=true` | only if `share_ai_history=true` | only if `share_ai_history=true` |
| Manage users / astronauts / devices | — | — | — | ✔ |
| Read audit log | — | — | — | ✔ |

## 2. Endpoints

### Auth
| Method | Path | Body → Response |
|---|---|---|
| POST | `/auth/login` | `{username, password}` → `{access_token, refresh_token, token_type:"bearer", expires_in, user}` |
| POST | `/auth/refresh` | `{refresh_token}` → same as login (refresh token rotated) |
| POST | `/auth/logout` | `{refresh_token}` → 204 (session revoked) |
| GET | `/auth/me` | → `user` |
| POST | `/auth/change-password` | `{current_password, new_password}` → 204 |
| POST | `/auth/recovery/issue` (admin) | `{user_id}` → `{reset_token, expires_at}` (shown once, 30 min) |
| POST | `/auth/recovery/reset` | `{username, reset_token, new_password}` → 204 |

`user` = `{id, username, full_name, role, astronaut_id|null, is_active, created_at}`.
Password policy: ≥ 10 chars. Login rate-limit: 5 failures / 5 min per username → 429.

### Users & astronauts (admin unless noted)
| Method | Path | Notes |
|---|---|---|
| GET/POST | `/users` | create: `{username, full_name, role, password, astronaut_id?}` |
| PATCH | `/users/{id}` | `{full_name?, role?, is_active?}` |
| GET | `/astronauts` | operator/medical/admin: all; astronaut: self only |
| POST | `/astronauts` | `{astronaut_id?, full_name, call_sign?, date_of_birth?, mission?, share_ai_history?:false}` |
| GET | `/astronauts/{astronaut_id}` | profile + assigned device + current status |
| PATCH | `/astronauts/{astronaut_id}` | astronaut may PATCH own `share_ai_history` only |

### Devices
| Method | Path | Notes |
|---|---|---|
| GET | `/devices` | list with `online`, `last_seen_at`, watch-pack `battery_pct`, `battery_mv`, `battery_charging`, `battery_valid`, `sensors`, and `fw_version` |
| POST | `/devices` (admin) | `{device_id, label?}` → `{device, device_token}` (token shown ONCE) |
| POST | `/devices/{device_id}/assign` (admin) | `{astronaut_id|null}`; publishes retained `down/config` |
| POST | `/devices/{device_id}/rotate-token` (admin) | → `{device_token}` |
| GET | `/devices/{device_id}/health?hours=24` | device_health time series |
| POST | `/devices/{device_id}/ble-telemetry` (human JWT) | Authenticated browser BLE bridge for an assigned device; accepts `vitals.live` samples and `crew.message.ack` LCD receipts through the normal ingestion pipeline. |

### Device-facing (auth: `Device`)
| Method | Path | Notes |
|---|---|---|
| POST | `/device/telemetry` | body: one envelope or `{"messages":[envelope,...]}` → `{"msg_ids":[...], "event_ids":[...], "duplicates":[...]}` (same as MQTT ack) |
| GET | `/device/sync` | → `{config, baseline|null, reminders: reminders.snapshot, time: {utc}}` |
| POST | `/device/assistant` | `assistant.request` payload → `assistant.response` payload (synchronous) |

### Vitals & sessions
| Method | Path | Notes |
|---|---|---|
| GET | `/astronauts/{id}/vitals/latest` | latest reading + per-metric quality + age_s + `source` |
| GET | `/astronauts/{id}/vitals?from=&to=&bucket=&limit=&include_simulated=` | `bucket`: `raw`, `1m`, `5m`, `15m`, `1h`, `auto` (default; picks so ≤ 1500 points). Raw responses include saved values, quality flags, and z-scores; `limit` (1–5000) returns the newest raw rows and `count` reports all rows in the requested range. Aggregates use **GOOD readings only**; `n_good/n` exposes exclusion. `analysis` adds Python-derived medians, ranges, linear trend rates, and learned-baseline z-score excursion counts. `include_simulated=false` limits results to genuine hardware readings. |
| GET | `/astronauts/{id}/sessions?limit=` | monitoring sessions |

### Baselines
| Method | Path | Notes |
|---|---|---|
| GET | `/astronauts/{id}/baseline` | `{current: approved version|null, candidate: pending version|null, status, training_duration_s, valid_observations, confidence, last_updated, version}` |
| GET | `/astronauts/{id}/baseline/versions` | history with diffs |
| POST | `/astronauts/{id}/baseline/recompute` (medical/admin) | creates a new version; auto-approved only for first `provisional` build, otherwise `pending_review` |
| POST | `/baseline-versions/{version_id}/review` (medical_officer) | `{decision:"approve"|"reject", note}`; approve → publishes retained `down/baseline` |

### Alerts
| Method | Path | Notes |
|---|---|---|
| GET | `/alerts?astronaut_id=&status=&level=&since=&limit=` | status: `open`, `acknowledged`, `resolved` |
| POST | `/alerts/{alert_id}/acknowledge` | `{note?}` |
| POST | `/alerts/{alert_id}/review` (medical) | `{classification:"true_positive"|"false_positive"|"artefact"|"undetermined", note}` |

### SOS
| Method | Path | Notes |
|---|---|---|
| GET | `/sos?status=&astronaut_id=` | list |
| GET | `/sos/{event_id}` | detail incl. status history |
| POST | `/sos` (astronaut) | `{event_id (client-generated), trigger:"mobile", triggered_at, latest_vitals?}` idempotent |
| POST | `/sos/{event_id}/acknowledge` | `{note?}` → publishes `down/sos` |
| POST | `/sos/{event_id}/resolve` | `{note}` (required) → publishes `down/sos` |
| POST | `/sos/{event_id}/cancel-request` (astronaut) | records cancel request; does NOT resolve |

### Reminders
| Method | Path | Notes |
|---|---|---|
| GET | `/reminders?astronaut_id=&status=` | |
| POST | `/reminders` | `{reminder_id? (client uuid), astronaut_id, title, category, due_at, repeat, repeat_interval_min, notes}` idempotent on `reminder_id` |
| PATCH | `/reminders/{reminder_id}` | partial update |
| POST | `/reminders/{reminder_id}/events` | `{event_id, action, at, snooze_until?}` idempotent on `event_id` |
| GET | `/reminders/{reminder_id}/events` | |

Every reminder change pushes `down/reminders` snapshot to the astronaut's device and a
WebSocket `reminder` event.

### Crew messages
| POST | `/astronauts/{id}/messages` | `{text, priority:"normal"|"urgent"}` → stores the message and publishes `down/message`; `delivery_status` is `queued` until the assigned wearable acknowledges LCD receipt. Legacy rows may report `legacy_unconfirmed` |
| POST | `/astronauts/{id}/messages/upload` | multipart text file plus `priority` and optional `note`; same durable delivery and receipt flow |
| GET | `/astronauts/{id}/messages` | |

Wearables acknowledge received LCD messages with the reliable `crew.message.ack` uplink envelope containing `payload.message_id`. The server returns its normal reliable-envelope ACK after updating the dashboard delivery status.

### Assistant
| Method | Path | Notes |
|---|---|---|
| POST | `/assistant/ask` | `{question, astronaut_id?, speak?:false, channel?:"app"}` → `AssistantAnswer` |
| POST | `/assistant/voice` | `multipart/form-data` (`audio` WAV) or raw `audio/L16;rate=16000` body; query `astronaut_id`, `speak` → `AssistantAnswer` + `transcript` |
| GET | `/assistant/audio/{audio_id}.wav?fmt=pcm16|u8_16k` | synthesized speech |
| GET | `/assistant/history?astronaut_id=&limit=` | subject to privacy rule |

`AssistantAnswer` = `{answer, intent, data_facts:[{label, value, unit, quality, measured_at, source:"sensor"}],
sources:[{n, title, authors, year, doi, url, page, verification_status}], model|null, used_llm:bool,
latency_ms:{total, retrieval, llm, stt?, tts?}, audio_url|null, disclaimer}`.

### Dashboard, sync, reports, audit, health
| Method | Path | Notes |
|---|---|---|
| GET | `/dashboard/overview` | per astronaut: device online, last_seen, latest vitals, overall level, open alerts, active SOS, pending reminders, battery, baseline status |
| GET | `/sync/changes?since=` | `{server_time, reminders, reminder_events, alerts, sos_events, messages}` changed since timestamp |
| POST | `/sync/push` | `{reminders:[], reminder_events:[], sos_events:[]}` idempotent → `{accepted:[ids], duplicates:[ids], rejected:[{id, reason}]}` |
| GET | `/reports/astronauts/{id}/vitals.csv?from=&to=` | raw readings CSV incl. quality columns |
| GET | `/reports/astronauts/{id}/summary.pdf?from=&to=` | PDF summary (stats, alerts, SOS, baseline) |
| GET | `/audit-logs?limit=&actor=&action=` (admin) | |
| GET | `/health` (no auth) | `{status, db, mqtt, ollama, vector_db, version}` |

## 3. WebSocket `/api/v1/ws?token=`

Server → client messages:
```json
{"type": "vitals.live" | "alert" | "sos" | "reminder" | "device.status" | "message" | "baseline" | "session",
 "astronaut_id": "AST-001", "device_id": "HW2-...", "ts_utc": "...Z", "source": "device|simulator|...", "data": { } }
```
`data` is the corresponding protocol payload (PROTOCOL.md §6) or the REST resource for
`alert`/`sos`/`reminder`. Astronaut users only receive their own events. Client may send
`{"type":"ping"}` → `{"type":"pong"}`.
