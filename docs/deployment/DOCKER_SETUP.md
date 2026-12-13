# HW-2 Docker & Habitat Server Deployment Guide

**Compose Specification:** [docker-compose.yml](../../docker-compose.yml)

---

## 1. Containerized Service Stack

`docker-compose.yml` orchestrates the complete production-structured habitat base station:

| Container Service | Image / Build | Internal / Host Ports | Role |
|---|---|---|---|
| `postgres` | `postgres:16-alpine` | `127.0.0.1:5432 -> 5432` | Primary structured database auto-initialized with `schema_postgres.sql` |
| `mosquitto` | `eclipse-mosquitto:2` | `1883:1883`, `8883:8883` | Authenticated MQTT broker with per-wearable `%u` ACLs (`infra/mosquitto/config/`) |
| `qdrant` | `qdrant/qdrant:v1.12.4` | `127.0.0.1:6333 -> 6333` | Persistent vector store for aerospace biomedical RAG chunks |
| `backend` | `./backend/Dockerfile` | `8000:8000` | FastAPI REST + WebSocket hub + MQTT gateway + baseline/alert engine |
| `dashboard` | `./dashboard/Dockerfile` | `8080:80` | Nginx-served Mission Control web application (proxies `/api` to `backend:8000`) |
| `mobile` | `./mobile/Dockerfile` | `8081:80` | Nginx-served Astronaut Mobile PWA |
| `ollama` *(optional profile)* | `ollama/ollama:latest` | `127.0.0.1:11434 -> 11434` | Optional containerized LLM (by default `backend` connects to host GPU Ollama via `host.docker.internal:11434`) |

---

## 2. Step-by-Step Deployment

### Step 1 — Configure `.env` Secrets
`docker-compose.yml` enforces mandatory non-empty secrets (`:?` interpolation)—containers refuse to boot with blank credentials:

```powershell
Copy-Item .env.example .env
```
Populate `.env` with freshly generated values:
```powershell
python -c "import secrets; print('POSTGRES_PASSWORD=' + secrets.token_urlsafe(24)); print('JWT_SECRET=' + secrets.token_urlsafe(48)); print('MQTT_SERVICE_PASSWORD=' + secrets.token_urlsafe(24))"
```

### Step 2 — Generate Mosquitto Service Password File
Initialize `infra/mosquitto/config/passwd` with the backend service credentials and your first wearable:
```powershell
python scripts/provision_device.py --device-id HW2-24A16012AB3C --write-mosquitto
```

### Step 3 — Ensure Host GPU Ollama Is Running
```powershell
ollama serve
ollama pull qwen2.5:1.5b
```
*(Alternatively, pass `--profile ollama` to `docker compose` to run Ollama inside Docker.)*

### Step 4 — Build and Launch the Stack
```powershell
docker compose up -d --build
docker compose ps
```

### Step 5 — Seed Accounts & Ingest Aerospace Knowledge Base
```powershell
docker compose exec backend python scripts/initialize_database.py --demo
docker compose exec backend python scripts/ingest_research.py --rebuild --stats
```
Record the one-time randomized user passwords and wearable tokens printed by `--demo`.

---

## 3. Verification & Operations

* **Health Check:** `curl http://localhost:8000/api/v1/health` → verifies `db: "ok"`, `mqtt: "ok"`, `vector_db: "ok"`, and `ollama: "ok"`.
* **Mission Control Dashboard:** Open `http://localhost:8080`
* **Astronaut Mobile App:** Open `http://localhost:8081`
* **Simulated Telemetry Smoke Test:**
  ```powershell
  python scripts/device_simulator.py --device-id HW2-24A16012AB3C --token <DEVICE_TOKEN> --transport mqtt --scenario hr_drift_amber --duration 70 --interval 0.1
  ```
* **Backup PostgreSQL Volume:**
  ```powershell
  docker compose exec postgres pg_dump -U hw2 hw2 > backup_hw2.sql
  ```
