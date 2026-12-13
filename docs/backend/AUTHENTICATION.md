# HW-2 Authentication & Identity Management

---

## 1. Human Account Security Architecture

1. **Password Storage:** Passwords (`≥ 10` characters enforced) are hashed directly with **`bcrypt` (`rounds = 12`)** using unique per-user salts (`backend/app/services/auth.py`). Plaintext passwords are never logged or persisted.
2. **Dual-Token Session Model:**
   * **Access Token (`15 min` TTL):** Stateless `HS256` JWT carrying `sub` (user ID), `username`, `role`, `astronaut_id`, `iat`, `exp`, and unique `jti`. Checked against `users.is_active` on every request so deactivated accounts lose access immediately.
   * **Refresh Token (`7 days` TTL):** 384-bit CSPRNG opaque token (`secrets.token_urlsafe(48)`). Only `SHA-256(refresh_token)` is stored in `auth_sessions`.
3. **Refresh Rotation & Logout Revocation:**
   * Calling `POST /api/v1/auth/refresh` atomically marks the presented `auth_sessions` row `revoked_at = now`, records `replaced_by_hash`, and issues a fresh access + refresh pair.
   * Calling `POST /api/v1/auth/logout` sets `revoked_at = now`, terminating the session immediately.
4. **Brute-Force Rate Limiting:**
   * Both an in-memory sliding window and persistent `users.failed_login_count` / `first_failed_login_at` enforce a lockout (`HTTP 429 login_rate_limited`) after `5` failed attempts within `5 minutes`, surviving process restarts.
5. **Offline Account Recovery:**
   * Because habitat deployments have no external email provider, an `admin` can issue a single-use, 30-minute recovery token (`POST /api/v1/auth/recovery/issue`), stored SHA-256-hashed on `users.recovery_token_hash`. Consuming the token via `POST /api/v1/auth/recovery/reset` rotates the password, clears lockout counters, revokes all prior refresh sessions, and writes an `audit_logs` record.

---

## 2. Wearable Device Registration & Astronaut Binding

Every ESP32 wearable derives a hardware-unique identifier from its factory eFuse MAC (`HW2-<12HEX>`, e.g., `HW2-24A16012AB3C`) and authenticates independently of human passwords:

1. **One-Time Cryptographic Device Token:** Registration (`POST /api/v1/devices` or `scripts/provision_device.py`) generates a 32-byte random token, displays it **once** for NVS serial provisioning (`prov token <token>`), and stores `SHA-256(token)` in `devices.token_hash` (plus PBKDF2-SHA512 `$7$` in Mosquitto's password file).
2. **Constant-Time Verification:** HTTP device endpoints verify `Authorization: Device <device_id>:<token>` using `hmac.compare_digest` against `devices.token_hash`.
3. **Server-Authoritative Astronaut Assignment:**
   * Wearables are bound 1-to-1 to an astronaut via `POST /api/v1/devices/{id}/assign`.
   * Although uplink envelopes include the wearable's cached `astronaut_id`, the ingestion pipeline **always overrides** it with `devices.astronaut_id` from the database and records a `device_assignment_mismatch` audit event if the cached field differs.

---

## 3. Four-Role Authorization Matrix

| Operation | `astronaut` | `operator` | `medical_officer` | `admin` |
|---|---|---|---|---|
| View vitals, sessions, baselines, alerts, SOS, reminders | Own `astronaut_id` only | All crew | All crew | All crew |
| Trigger SOS / Request SOS cancel | Own `astronaut_id` | — | — | — |
| Acknowledge / Resolve SOS (mandatory note) | — | ✔ | ✔ | ✔ |
| Create / Update / Action reminders | Own `astronaut_id` | Any crew | Any crew | Any crew |
| Send crew messages to watch | — | ✔ | ✔ | ✔ |
| Acknowledge alerts | — | ✔ | ✔ | ✔ |
| Classify alerts (`true_positive` / `artefact` / etc.) | — | — | ✔ | ✔ |
| Recompute baseline candidate | — | — | ✔ | ✔ |
| **Approve / Reject personal baseline version** | — | — | **✔** | — *(medical authority only)* |
| View astronaut AI conversation history | Own only | Only if `share_ai_history=true` | Only if `share_ai_history=true` | Only if `share_ai_history=true` |
| Manage users, issue recovery tokens, register/assign devices, read audit logs | — | — | — | ✔ |
