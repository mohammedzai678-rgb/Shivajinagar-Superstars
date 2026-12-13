"""FastAPI application entrypoint for the HW-2 Astronaut Vitals Wearable base station.

Run from repository root:
    uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.config import get_settings
from backend.app.database.session import get_session_factory, init_db
from backend.app.exceptions import register_exception_handlers
from backend.app.routers import (
    alerts_sos,
    assistant,
    auth,
    devices,
    exercises,
    reminders_messages,
    system_reports_sync,
    users_astronauts,
    vitals_baselines,
    ws,
)
from backend.app.services.ingestion import check_offline_devices
from backend.app.services.mqtt_gateway import mqtt_gateway
from backend.app.services.ws_hub import ws_hub

logger = logging.getLogger("hw2.main")


async def _device_watchdog_loop(interval_s: int) -> None:
    """Background watchdog checking for >90 s silent devices while monitoring."""
    while True:
        await asyncio.sleep(max(1, interval_s))
        session_factory = get_session_factory()
        db = session_factory()
        try:
            check_offline_devices(db)
        except Exception as exc:
            db.rollback()
            logger.warning("Device watchdog iteration error: %s", exc)
        finally:
            db.close()


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    init_db()
    ws_hub.bind_loop(asyncio.get_running_loop())
    mqtt_gateway.start()
    watchdog_task = asyncio.create_task(_device_watchdog_loop(settings.WATCHDOG_INTERVAL_SECONDS))
    try:
        yield
    finally:
        watchdog_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watchdog_task
        mqtt_gateway.stop()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="HW-2 Astronaut Vitals Wearable — Mission Control API",
        version="1.0.0",
        description=(
            "Local-first aerospace physiological telemetry, individualized robust baseline "
            "learning, tiered alerting, SOS response, offline synchronization, and local RAG assistant API. "
            "Research prototype — not a certified medical device."
        ),
        lifespan=lifespan,
    )

    dev_lan_regex = (
        r"^https?://(localhost|127\.0\.0\.1|\[::1\]|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?$"
        if settings.HW2_ENV == "development"
        else None
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_origin_regex=dev_lan_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)

    api_prefix = "/api/v1"
    app.include_router(auth.router, prefix=api_prefix)
    app.include_router(users_astronauts.router, prefix=api_prefix)
    app.include_router(devices.router, prefix=api_prefix)
    app.include_router(vitals_baselines.router, prefix=api_prefix)
    app.include_router(alerts_sos.router, prefix=api_prefix)
    app.include_router(reminders_messages.router, prefix=api_prefix)
    app.include_router(exercises.router, prefix=api_prefix)
    app.include_router(assistant.router, prefix=api_prefix)
    app.include_router(system_reports_sync.router, prefix=api_prefix)
    app.include_router(ws.router, prefix=api_prefix)

    # Convenience root & health probes
    app.add_api_route(
        "/",
        lambda: {
            "service": "HW-2 Astronaut Vitals Wearable — Mission Control API",
            "status": "ok",
            "version": "1.0.0",
            "health": "/api/v1/health",
            "docs": "/docs",
        },
        methods=["GET"],
        tags=["health"],
    )
    app.add_api_route("/health", system_reports_sync.get_health, methods=["GET"], tags=["health"])
    return app


app = create_app()
