"""Verify connectivity to all HW-2 Base Station services (DB, MQTT, Ollama, Qdrant, API)."""
from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.config import get_settings
from backend.app.database.session import check_db_health


def check_tcp(host: str, port: int, timeout: float = 1.5) -> str:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return "ok"
    except Exception as exc:
        return f"unreachable ({exc.__class__.__name__})"


def run_checks(api_base: str = "http://localhost:8000") -> dict[str, str]:
    settings = get_settings()
    report: dict[str, str] = {}

    # 1. Database
    report["database_url_kind"] = "sqlite" if settings.effective_database_url.startswith("sqlite") else "postgresql"
    report["database"] = check_db_health()

    # 2. MQTT Broker
    if settings.MQTT_ENABLED:
        report["mqtt_broker"] = check_tcp(settings.MQTT_HOST, settings.MQTT_PORT)
    else:
        report["mqtt_broker"] = "disabled (HTTP telemetry fallback active)"

    # 3. Local Ollama
    try:
        r = httpx.get(f"{settings.OLLAMA_URL.rstrip('/')}/api/tags", timeout=2.0)
        if r.status_code == 200:
            models = [m.get("name", "") for m in r.json().get("models", [])]
            report["ollama"] = f"ok (models: {', '.join(models) or 'none pulled'})"
        else:
            report["ollama"] = f"http_{r.status_code}"
    except Exception:
        report["ollama"] = "unreachable (start with 'ollama serve')"

    # 4. Vector Database (Qdrant)
    if settings.QDRANT_URL.strip():
        try:
            r = httpx.get(f"{settings.QDRANT_URL.rstrip('/')}/collections", timeout=2.0)
            report["qdrant"] = "ok" if r.status_code == 200 else f"http_{r.status_code}"
        except Exception:
            report["qdrant"] = "unreachable"
    else:
        qpath = Path(settings.QDRANT_PATH)
        report["qdrant"] = f"embedded ({'ready' if qpath.exists() else 'not_ingested_yet'} at {qpath})"

    # 5. FastAPI HTTP endpoint
    try:
        r = httpx.get(f"{api_base.rstrip('/')}/api/v1/health", timeout=2.0)
        report["backend_api"] = "ok" if r.status_code == 200 else f"http_{r.status_code}"
    except Exception:
        report["backend_api"] = "not_running (start with 'uvicorn backend.app.main:app --port 8000')"

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Check HW-2 Base Station service health.")
    parser.add_argument("--api-base", default="http://localhost:8000")
    args = parser.parse_args()
    results = run_checks(api_base=args.api_base)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
