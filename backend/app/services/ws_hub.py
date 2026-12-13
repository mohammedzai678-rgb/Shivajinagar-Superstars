"""Real-time WebSocket hub (API_CONTRACT.md §3: ``/api/v1/ws?token=``).

Supports low-latency broadcasting from both async endpoints and background
threads (sync route handlers, MQTT gateway, watchdog) while enforcing
per-astronaut visibility scoping.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket

from backend.app.models.entities import iso_utc, utcnow

logger = logging.getLogger("hw2.ws")


@dataclass
class WSClient:
    websocket: WebSocket
    user_id: int
    username: str
    role: str
    astronaut_id: str | None


class WebSocketHub:
    def __init__(self) -> None:
        self._clients: list[WSClient] = []
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def register(
        self,
        websocket: WebSocket,
        user_id: int,
        username: str,
        role: str,
        astronaut_id: str | None,
    ) -> WSClient:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        await websocket.accept()
        client = WSClient(
            websocket=websocket,
            user_id=user_id,
            username=username,
            role=role,
            astronaut_id=astronaut_id,
        )
        with self._lock:
            self._clients.append(client)
        return client

    def unregister(self, client: WSClient) -> None:
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)

    @staticmethod
    def _can_receive(client: WSClient, astronaut_id: str | None) -> bool:
        if client.role in ("operator", "medical_officer", "admin"):
            return True
        if client.role == "astronaut":
            return astronaut_id is not None and client.astronaut_id == astronaut_id
        return False

    async def broadcast(
        self,
        msg_type: str,
        data: dict[str, Any],
        astronaut_id: str | None = None,
        device_id: str | None = None,
        ts_utc: str | None = None,
        source: str = "server",
    ) -> None:
        envelope = {
            "type": msg_type,
            "astronaut_id": astronaut_id,
            "device_id": device_id,
            "ts_utc": ts_utc or iso_utc(utcnow()),
            "source": source,
            "data": data,
        }
        with self._lock:
            targets = [c for c in self._clients if self._can_receive(c, astronaut_id)]

        stale: list[WSClient] = []
        for client in targets:
            try:
                await client.websocket.send_json(envelope)
            except Exception:
                stale.append(client)

        if stale:
            with self._lock:
                for c in stale:
                    if c in self._clients:
                        self._clients.remove(c)

    def broadcast_from_thread(
        self,
        msg_type: str,
        data: dict[str, Any],
        astronaut_id: str | None = None,
        device_id: str | None = None,
        ts_utc: str | None = None,
        source: str = "server",
    ) -> None:
        """Schedule a non-blocking WebSocket broadcast from sync code or MQTT thread."""
        with self._lock:
            has_clients = bool(self._clients)
        if not has_clients:
            return

        loop = self._loop
        if loop is None or loop.is_closed():
            return

        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        coro = self.broadcast(
            msg_type=msg_type,
            data=data,
            astronaut_id=astronaut_id,
            device_id=device_id,
            ts_utc=ts_utc,
            source=source,
        )
        if running_loop is loop:
            loop.create_task(coro)
        else:
            try:
                asyncio.run_coroutine_threadsafe(coro, loop)
            except Exception as exc:
                logger.debug("WS broadcast skipped: %s", exc)


ws_hub = WebSocketHub()
