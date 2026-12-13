# HW-2 Local Setup Guide (Standalone Workstation Mode)

This guide runs the complete HW-2 base station, AI/RAG stack, Mission Control dashboard, Astronaut mobile PWA, and wearable device simulator **natively on a local machine without requiring Docker or internet connectivity** (once dependencies are installed).

---

## 1. Prerequisites

| Component | Tested Version | Purpose |
|---|---|---|
| **Python** | `3.12+` | FastAPI backend, baseline/alert engine, Qdrant RAG, simulator |
| **Node.js & npm** | `Node 20+` (`25.8` tested) | Mission Control dashboard (`dashboard/`) & Mobile PWA (`mobile/`) |
| **Ollama** | `0.40+` | Local LLM inference (`qwen2.5:1.5b` or `qwen2.5:3b`) |
| **PlatformIO Core** | `6.2+` (`python -m platformio`) | Building and flashing `firmware/` to ESP32 DevKit V1 |
| **Eclipse Mosquitto** *(optional)* | `2.0+` | Local MQTT broker (HTTP device telemetry works automatically when Mosquitto is not running) |

---

## 2. Environment Configuration

1. Copy `.env.example` to `.env` at the repository root:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Generate strong local secrets and configure standalone SQLite + embedded Qdrant mode in `.env`:
   ```powershell
   python -c "import secrets; print('JWT_SECRET=' + secrets.token_urlsafe(48))"
   ```
   Recommended standalone `.env` values:
   ```ini
   HW2_ENV=development
   HW2_DATA_DIR=./data
   DATABASE_URL=sqlite:///./data/hw2.db
   JWT_SECRET=<paste-generated-secret>
   MQTT_ENABLED=false
   OLLAMA_URL=http://localhost:11434
   OLLAMA_MODEL=qwen2.5:1.5b
   EMBEDDING_PROVIDER=hashing
   QDRANT_URL=
   QDRANT_PATH=./data/qdrant
   # Leave VITE_API_BASE unset to use the dev server's same-origin /api proxy.
   ```
   *(If local Mosquitto or PostgreSQL is running, set `MQTT_ENABLED=true` and `DATABASE_URL=postgresql+psycopg2://...` accordingly.)*

---

## 3. Install Dependencies

### Python Backend & AI Packages
```powershell
pip install -r backend/requirements.txt
pip install -r ai/requirements.txt
```
*(Optional local speech packages: `pip install faster-whisper piper-tts` — the system degrades gracefully with clear HTTP `503` guidance if speech models are not installed.)*

### Frontend Clients
```powershell
Set-Location dashboard; npm install; Set-Location ..
Set-Location mobile; npm install; Set-Location ..
```

---

## 4. Initialize Database & Ingest Aerospace Research Knowledge Base

1. **Create database tables and demo/admin accounts:**
   ```powershell
   # Creates tables + randomized demo accounts (printed once to console; never hardcoded)
   python scripts/initialize_database.py --demo
   ```
2. **Ingest verified biomedical research notes, emergency protocols, and technical docs into Qdrant:**
   ```powershell
   python scripts/ingest_research.py --rebuild --stats
   ```

---

## 5. Start Services

Open separate terminals from the repository root:

1. **Local Ollama Server** *(optional for personal sensor queries; required for generative research synthesis)*:
   ```powershell
   ollama serve
   # Ensure model exists: ollama pull qwen2.5:1.5b
   ```
2. **FastAPI Base Station Backend (`:8000`):**
   ```powershell
   uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
   ```
3. **Mission Control Web Dashboard (`:5173`):**
   ```powershell
   Set-Location dashboard
   npm run dev
   ```
4. **Astronaut Mobile Application (`:5174`):**
   ```powershell
   Set-Location mobile
   npm run dev
   ```
   On localhost, the Crew Companion PWA can be installed from a supported browser. Its app shell works offline after the first visit; cached health data and queued changes are stored in that browser on that device.
5. **(Optional) Wearable Simulator for Benchless End-to-End Verification:**
   ```powershell
   # Use the device_id and one-time device_token printed by initialize_database.py --demo (or provision_device.py)
   python scripts/device_simulator.py --transport http --scenario rest
   ```
   *Note: All simulator frames carry `source="simulator"` and display a prominent **SIMULATED** badge in both the dashboard and mobile app.*

---

## 6. Flash & Provision Physical ESP32 Wearable

```powershell
Set-Location firmware
python -m platformio run -e esp32dev --target upload
python -m platformio device monitor -b 115200
```
At the `115200` baud serial console, provision Wi-Fi and the one-time device token registered via `python scripts/provision_device.py --device-id HW2-<12HEX>`:
```text
prov wifi <HABITAT_SSID> <WIFI_PASSWORD>
prov mqtt <BASE_HOST_IP> 1883
prov api http://<BASE_HOST_IP>:8000
prov token <ONE_TIME_DEVICE_TOKEN>
diag i2c
diag sensors
status
```
Credentials are stored exclusively in ESP32 NVS flash and never appear in source files.
