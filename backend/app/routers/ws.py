"""WebSocket endpoint ``/api/v1/ws?token=`` (API_CONTRACT.md §3)."""
from __future__ import annotations

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from backend.app.database.session import get_session_factory
from backend.app.exceptions import AppError
from backend.app.models.entities import User
from backend.app.services.auth import decode_access_token
from backend.app.services.ws_hub import ws_hub

router = APIRouter(tags=["websocket"])


@router.websocket("/ws")
async def websocket_stream(
    websocket: WebSocket,
    token: str | None = Query(default=None),
) -> None:
    if not token:
        await websocket.close(code=4401, reason="Missing access JWT token")
        return

    try:
        claims = decode_access_token(token)
        user_id = int(claims["sub"])
    except (AppError, KeyError, ValueError):
        await websocket.close(code=4401, reason="Invalid or expired access token")
        return

    session_factory = get_session_factory()
    db = session_factory()
    try:
        user = db.get(User, user_id)
        if user is None or not user.is_active:
            await websocket.close(code=4401, reason="Account disabled or missing")
            return
        username = user.username
        role = user.role
        astronaut_id = user.astronaut_id
    finally:
        db.close()

    client = await ws_hub.register(
        websocket=websocket,
        user_id=user_id,
        username=username,
        role=role,
        astronaut_id=astronaut_id,
    )
    try:
        while True:
            msg = await websocket.receive_json()
            if isinstance(msg, dict) and msg.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        ws_hub.unregister(client)
