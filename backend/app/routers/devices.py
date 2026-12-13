"""Devices & Device-facing HTTP transport endpoints (API_CONTRACT.md §2 — Devices)."""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.deps import (
    get_authenticated_device,
    get_client_ip,
    get_current_user,
    require_roles,
)
from backend.app.exceptions import AppError
from backend.app.models.entities import Astronaut, Device, DeviceHealth, User, iso_utc, utcnow
from backend.app.schemas.api import (
    DeviceAssignRequest,
    DeviceAssistantRequest,
    DeviceCreateRequest,
    ProtocolEnvelope,
)
from backend.app.services.assistant_service import ask_assistant
from backend.app.services.audit import record_audit
from backend.app.services.auth import generate_device_token
from backend.app.services.downlink import (
    build_approved_baseline_payload,
    build_config_payload,
    build_recent_crew_messages_payload,
    build_reminders_snapshot_payload,
    pop_undelivered_crew_messages,
    push_baseline_to_astronaut,
    push_config_to_device,
)
from backend.app.services.ingestion import process_device_envelopes
from backend.app.services.serializers import serialize_device, serialize_device_health

router = APIRouter(tags=["devices"])


@router.get("/devices")
def list_devices(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(Device).order_by(Device.device_id.asc())
    if user.role == "astronaut":
        if not user.astronaut_id:
            return []
        stmt = stmt.where(Device.astronaut_id == user.astronaut_id)
    rows = db.scalars(stmt).all()
    return [serialize_device(d) for d in rows]


@router.post("/devices", status_code=status.HTTP_201_CREATED)
def register_device(
    body: DeviceCreateRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.get(Device, body.device_id) is not None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            f"Device '{body.device_id}' is already registered.",
            code="device_conflict",
        )

    raw_token, token_hash = generate_device_token()
    now = utcnow()
    device = Device(
        device_id=body.device_id,
        label=body.label,
        token_hash=token_hash,
        online=False,
        monitoring=False,
        created_at=now,
        updated_at=now,
    )
    db.add(device)
    record_audit(
        db,
        actor=admin.username,
        actor_role=admin.role,
        action="device_registered",
        target_type="device",
        target_id=device.device_id,
        ip_address=get_client_ip(request),
        details={"label": device.label},
    )
    db.commit()
    return {"device": serialize_device(device), "device_token": raw_token}


@router.post("/devices/{device_id}/assign")
def assign_device(
    device_id: str,
    body: DeviceAssignRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    device = db.get(Device, device_id)
    if device is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Device '{device_id}' not found.", code="device_not_found")

    if body.astronaut_id is not None:
        ast = db.get(Astronaut, body.astronaut_id)
        if ast is None:
            raise AppError(
                status.HTTP_404_NOT_FOUND,
                f"Astronaut '{body.astronaut_id}' not found.",
                code="astronaut_not_found",
            )
        # Unassign any previous device assigned to this astronaut so 1-to-1 assignment stays clean
        prev_devs = db.scalars(
            select(Device).where(
                Device.astronaut_id == body.astronaut_id,
                Device.device_id != device_id,
            )
        ).all()
        for pd in prev_devs:
            pd.astronaut_id = None
            pd.updated_at = utcnow()
            push_config_to_device(db, pd)

    old_ast = device.astronaut_id
    device.astronaut_id = body.astronaut_id
    device.updated_at = utcnow()

    push_config_to_device(db, device)
    if body.astronaut_id:
        push_baseline_to_astronaut(db, body.astronaut_id)

    record_audit(
        db,
        actor=admin.username,
        actor_role=admin.role,
        action="device_assigned",
        target_type="device",
        target_id=device.device_id,
        ip_address=get_client_ip(request),
        details={"previous_astronaut_id": old_ast, "astronaut_id": body.astronaut_id},
    )
    db.commit()
    return serialize_device(device)


@router.post("/devices/{device_id}/rotate-token")
def rotate_device_token(
    device_id: str,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    device = db.get(Device, device_id)
    if device is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Device '{device_id}' not found.", code="device_not_found")

    raw_token, token_hash = generate_device_token()
    device.token_hash = token_hash
    device.updated_at = utcnow()
    record_audit(
        db,
        actor=admin.username,
        actor_role=admin.role,
        action="device_token_rotated",
        target_type="device",
        target_id=device.device_id,
        ip_address=get_client_ip(request),
    )
    db.commit()
    return {"device_token": raw_token}


@router.get("/devices/{device_id}/health")
def get_device_health(
    device_id: str,
    hours: int = Query(default=24, ge=1, le=720),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    device = db.get(Device, device_id)
    if device is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Device '{device_id}' not found.", code="device_not_found")
    if user.role == "astronaut" and device.astronaut_id != user.astronaut_id:
        raise AppError(status.HTTP_403_FORBIDDEN, "Cannot view another astronaut's device.", code="forbidden")

    cutoff = utcnow() - timedelta(hours=hours)
    rows = db.scalars(
        select(DeviceHealth)
        .where(DeviceHealth.device_id == device_id, DeviceHealth.ts_utc >= cutoff)
        .order_by(DeviceHealth.ts_utc.asc())
    ).all()
    return [serialize_device_health(r) for r in rows]


# ---- Device-authenticated HTTP transport endpoints ----------------------

@router.post("/device/telemetry")
async def device_telemetry(
    request: Request,
    device: Device = Depends(get_authenticated_device),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    raw_body = await request.body()
    try:
        body = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        position = getattr(exc, "pos", getattr(exc, "start", 0))
        reason = getattr(exc, "msg", getattr(exc, "reason", "invalid UTF-8"))
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            f"Invalid telemetry JSON at byte {position}: {reason}.",
            code="invalid_telemetry_json",
        ) from exc
    if not isinstance(body, dict):
        raise AppError(status.HTTP_400_BAD_REQUEST, "Telemetry body must be a JSON object.", code="invalid_telemetry_json")
    if "messages" in body:
        messages = body["messages"]
        if not isinstance(messages, list):
            raise AppError(status.HTTP_400_BAD_REQUEST, "'messages' must be a JSON array.", code="invalid_messages")
    else:
        messages = [body]
    ack: dict[str, Any] = process_device_envelopes(
        db=db, authenticated_device=device, raw_envelopes=messages, via_mqtt=False
    )
    pending_crew_msgs = pop_undelivered_crew_messages(db, device.astronaut_id)
    if pending_crew_msgs:
        ack["messages"] = pending_crew_msgs
    return ack


@router.post("/devices/{device_id}/ble-telemetry")
def bridge_ble_telemetry(
    device_id: str,
    body: ProtocolEnvelope,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Bridge BLE telemetry and reliable LCD receipts from an authenticated browser session."""
    if user.role not in ("astronaut", "operator", "medical_officer", "admin"):
        raise AppError(status.HTTP_403_FORBIDDEN, "This account cannot bridge wearable telemetry.", code="forbidden_role")

    normalized_id = device_id.strip().upper()
    device = db.get(Device, normalized_id)
    if device is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Device '{normalized_id}' not found.", code="device_not_found")
    if body.device_id.strip().upper() != normalized_id:
        raise AppError(status.HTTP_403_FORBIDDEN, "Envelope device_id does not match the BLE device.", code="device_id_mismatch")
    if device.astronaut_id is None:
        raise AppError(
            status.HTTP_409_CONFLICT,
            "Assign this wearable to a crew profile before saving Bluetooth readings.",
            code="device_unassigned",
        )
    if user.role == "astronaut" and user.astronaut_id != device.astronaut_id:
        raise AppError(status.HTTP_403_FORBIDDEN, "Astronaut users can only bridge their assigned wearable.", code="forbidden_astronaut_scope")
    if body.type not in ("vitals.live", "crew.message.ack"):
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "Bluetooth bridge accepts live vitals and crew-message receipt envelopes only.",
            code="invalid_bridge_message",
        )

    device.transport = "BLE"
    # The browser authenticated the bridge with its user session and the selected
    # BLE device is bound to this server-side assignment. Do not trust identity or
    # provenance fields supplied by the BLE frame.
    envelope = body.model_copy(
        update={
            "device_id": device.device_id,
            "astronaut_id": device.astronaut_id,
            "source": "device",
            "time_src": "server",
            "ts_utc": iso_utc(utcnow()),
        }
    )
    return process_device_envelopes(
        db=db,
        authenticated_device=device,
        raw_envelopes=[envelope.model_dump()],
        via_mqtt=False,
    )


@router.get("/device/sync")
def device_sync(
    device: Device = Depends(get_authenticated_device),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = utcnow()
    device.online = True
    device.last_seen_at = now
    db.commit()
    return {
        "config": build_config_payload(db, device.astronaut_id),
        "baseline": build_approved_baseline_payload(db, device.astronaut_id),
        "reminders": build_reminders_snapshot_payload(db, device.astronaut_id),
        "messages": build_recent_crew_messages_payload(db, device.astronaut_id),
        "time": {"utc": iso_utc(now)},
    }


@router.post("/device/assistant")
def device_assistant(
    body: DeviceAssistantRequest,
    device: Device = Depends(get_authenticated_device),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    res = ask_assistant(
        db=db,
        question=body.text,
        astronaut_id=device.astronaut_id,
        channel="device",
        speak=body.want_audio,
        request_id=body.request_id,
    )
    compact_sources = [
        {"n": s["n"], "title": s["title"], "year": s.get("year")}
        for s in (res.get("sources") or [])[:3]
    ]
    return {
        "request_id": body.request_id,
        "text": res["answer"][:480],
        "intent": res["intent"],
        "sources": compact_sources,
        "audio_url": res.get("audio_url"),
        "error": None,
        "latency_ms": int(res["latency_ms"].get("total", 0)),
    }
