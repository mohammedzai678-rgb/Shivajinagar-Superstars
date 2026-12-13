# HW-2 Security & Privacy Architecture

Astronaut physiological telemetry, baseline vulnerability profiles, emergency logs, and AI medical-research queries constitute highly sensitive personal and operational health records. HW-2 implements defence-in-depth across identity, transport, storage, AI boundaries, and auditability.

---

## 1. Threat Model & Trust Boundaries

| Asset / Boundary | Primary Threats | Implemented Controls |
|---|---|---|
| **ESP32 Wearable → Base Station** | Rogue device injecting fake vitals or forged SOS; eavesdropping on another crew member's telemetry | Per-device cryptographic token (`32 random bytes`, stored SHA-256-hashed server-side); Mosquitto topic ACL jailing each device to `hw2/v1/devices/%u/#`; server-authoritative `astronaut_id` derivation (device-reported `astronaut_id` never trusted, mismatches audited); optional MQTTS (`8883`) / HTTPS. |
| **Crew & Mission Control Users** | Unauthorized cross-astronaut snooping; credential stuffing; stolen access token | Bcrypt password hashing; 15-min short-lived JWT access tokens + 7-day rotating SHA-256-hashed refresh sessions (`auth_sessions`); server-side session revocation on logout; login rate-limiting (`5` failures / `5 min` → HTTP `429`); strict 4-role RBAC. |
| **AI Conversation Privacy** | Mission operators viewing private astronaut health queries without consent | `astronauts.share_ai_history` opt-in boolean (default `false`); backend enforces HTTP `403` on `/api/v1/assistant/history` for `operator`, `medical_officer`, and `admin` unless the astronaut explicitly enables sharing. |
| **AI / RL Safety Boundary** | Prompt injection or RL policy altering alert thresholds, fabricating vitals, or dismissing active emergencies | Hard architectural separation: AI has **read-only** `AssistantDataProvider` access; numeric fact-guard rejects hallucinated sensor numbers; emergency protocol gate allows only `approval_status: approved` documents; RL agent is offline/non-medical only and cannot touch thresholds or SOS. |
| **Source Repository & Firmware Flash** | Hardcoded Wi-Fi passwords, JWT secrets, or API keys leaked in git or firmware binaries | Zero hardcoded secrets anywhere in repo; `.env` and `secrets.h` gitignored; `HW2_ENV=production` refuses startup if `JWT_SECRET` is missing/weak; firmware credentials provisioned at runtime into ESP32 NVS (`Preferences`). |

---

## 2. Role-Based Access Control (RBAC) Enforcement

Every FastAPI route declares explicit role dependencies validated against the database user record (`is_active == True`):

* **`astronaut`:** Scoped strictly to their linked `astronaut_id`. Cannot query other astronauts' vitals, alerts, baselines, reminders, or SOS records; cannot self-approve baselines or resolve SOS events.
* **`operator` (Mission Control Operator):** Fleet-wide visibility across crew telemetry, alerts, reminders, and SOS; authorized to acknowledge/resolve SOS (mandatory resolution note), acknowledge alerts, schedule reminders, and transmit crew messages. Cannot approve medical baseline shifts or manage user accounts.
* **`medical_officer`:** All operator monitoring capabilities plus authority to classify alert episodes (`true_positive`, `false_positive`, `artefact`, `undetermined`) and **approve or reject** personal baseline version updates (`POST /api/v1/baseline-versions/{id}/review`).
* **`admin`:** User account creation/deactivation, one-time password recovery token issuance (`30 min` expiry, single use), wearable registration/token rotation/astronaut assignment, and full immutable audit-log inspection.

---

## 3. Secret Management & Device Registration Lifecycle

1. **Zero-Default Production Boot:** In `HW2_ENV=production`, the backend validates at startup that `JWT_SECRET` (≥ 32 characters) and database credentials are explicitly provided via environment variables or Docker secrets, aborting boot otherwise.
2. **One-Time Device Tokens:** When an administrator registers a wearable (`POST /api/v1/devices` or `scripts/provision_device.py`), the backend generates 256 bits of CSPRNG entropy (`secrets.token_urlsafe(32)`), returns the plaintext token **once**, and persists only `SHA-256(token)` in `devices.token_hash` (and PBKDF2-SHA512 `$7$` in Mosquitto's `passwd` file). Compromised devices can have tokens rotated immediately via `POST /api/v1/devices/{id}/rotate-token`.
3. **ESP32 Local Storage Protection:** On hardware deployment, enabling **ESP32 Flash Encryption** and **Secure Boot v2** (supported by ESP-IDF / PlatformIO security fuses on production ESP32 revisions) encrypts both `NVS` (Wi-Fi & device token) and the `LittleFS` offline telemetry/SOS partitions at rest.

---

## 4. Encryption in Transit

* **Production Habitat LAN:** Place Nginx/Caddy TLS termination in front of FastAPI (`HTTPS` + `WSS`) and enable Mosquitto TLS listener (`port 8883`, `cafile`, `certfile`, `keyfile`, `tls_version tlsv1.2`+) using certificates signed by an offline Habitat Root CA.
* **Local Audio Privacy:** Voice capture (`16 kHz` PCM) and synthesized speech (`Piper` WAV) traverse only the local habitat link between the watch/mobile client and the local FastAPI host. No cloud STT, cloud TTS, or external LLM API is ever contacted.

---

## 5. Immutable Audit Trail

All security-sensitive and safety-critical actions write append-only records to `audit_logs` (`actor_user_id` or `actor_device_id`, `action`, `target_type`, `target_id`, `ip_address`, `metadata_json`, `created_at` UTC), including:
* Successful/failed logins, rate-limit lockouts, password changes, recovery token issuance/use, and session logouts.
* Device registration, token rotation, astronaut assignment changes, and `device_assignment_mismatch` anomalies.
* SOS creation, acknowledgement, cancel requests, and operator resolutions.
* Alert acknowledgements, medical classifications, and baseline version approvals/rejections.
