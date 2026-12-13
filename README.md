# HW-2 Astronaut Vitals System

HW-2 is a local-first research prototype for collecting wearable physiology and motion data, learning per-astronaut baselines, raising tiered alerts, and supporting a crew member with Mission Control and an offline-capable mobile app. It is **not a certified medical device** and must not replace mission medical procedures or clinical judgment.

## What is included

- **FastAPI base station** for authentication, crew and device management, telemetry ingestion, alerts, SOS, reminders, messaging, reports, synchronization, and the assistant API.
- **Mission Control dashboard** for fleet status, live alert and SOS response, baseline review, crew support, report export, account administration, and device provisioning. Browser Bluetooth samples are bridged into server storage and shown with quality and z-scores.
- **Astronaut Crew Companion PWA** for personal vitals, reminders, Mission Control messages, the research assistant, and queued offline reminder/SOS changes.
- **ESP32 firmware** with sensor drivers, alert processing, local storage, user interface, transport handling, and the serial provisioning console.
- **AI and knowledge retrieval** components with local model, embedding, vector database, and speech providers. The verified research index is built automatically the first time a research question needs it.
- **Docker habitat stack** for PostgreSQL, Mosquitto, Qdrant, the backend, and both web clients.

## Run locally

Follow [the standalone setup guide](docs/deployment/LOCAL_SETUP.md). In brief:

1. Install Python 3.12+, Node.js 20+, and the Python requirements from `backend/requirements.txt` and `ai/requirements.txt`.
2. Copy `.env.example` to `.env`, set a strong `JWT_SECRET`, and choose SQLite plus embedded Qdrant for a standalone setup.
3. Initialize local accounts with `python scripts/initialize_database.py --demo`. The script prints random demo passwords and the device token once; save them securely.
4. Start the API with `uvicorn backend.app.main:app --host 0.0.0.0 --port 8000`.
5. In separate terminals, run `npm install` and `npm run dev` from `dashboard/` and `mobile/`. The clients proxy `/api` to the local backend by default.
6. Open `http://localhost:5173` for Mission Control or `http://localhost:5174` for Crew Companion. To exercise telemetry without hardware, use `scripts/device_simulator.py` with the provisioned demo device credentials.

The PWA caches its app shell and stores crew data and pending offline changes in browser IndexedDB. Offline SOS submissions are clearly marked as **not received by Mission Control** until the outbox can sync. A connected wearable remains a separate emergency path.

## Run with Docker

See [the Docker deployment guide](docs/deployment/DOCKER_SETUP.md). Configure the required secrets in `.env`, prepare the Mosquitto password file, then run `docker compose up -d --build`. The dashboard is served on port `8080`, Crew Companion on `8081`, and the API on `8000`.

## Documentation map

- [System architecture](docs/architecture/SYSTEM_ARCHITECTURE.md)
- [Software architecture](docs/architecture/SOFTWARE_ARCHITECTURE.md)
- [Normative API contract](protocol/API_CONTRACT.md)
- [Wire protocol](protocol/PROTOCOL.md) and [data formats](protocol/DATA_FORMATS.md)
- [Backend API guide](docs/backend/API_DOCUMENTATION.md)
- [Authentication](docs/backend/AUTHENTICATION.md), [database](docs/backend/DATABASE_SCHEMA.md), and [offline synchronization](docs/backend/SYNCHRONIZATION.md)
- [Security notes](docs/deployment/SECURITY.md)
- [Hardware audit](docs/hardware/HARDWARE_AUDIT.md) and [sensor validation protocol](docs/testing/SENSOR_ACCURACY.md)
- [Biomedical validation protocol](docs/biomedical/VALIDATION_PROTOCOL.md)

## Development notes

- API version: `/api/v1`; interactive API documentation: `/docs`.
- Frontend development servers: dashboard `5173`, mobile PWA `5174`.
- Firmware builds use PlatformIO configuration in `firmware/platformio.ini`.
- Simulator data is marked `source="simulator"` and displayed as simulated in the client.
- Secret values, Mosquitto credentials, device tokens, and generated local data do not belong in source control.
