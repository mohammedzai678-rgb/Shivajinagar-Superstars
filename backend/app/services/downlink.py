"""Normative downlink payload builders and MQTT publishing helpers (PROTOCOL.md §3.2, §6.9-6.14)."""
from __future__ import annotations

import copy
import secrets
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.alerts.engine import DEFAULT_SAFETY_NET
from backend.app.baseline.engine import build_downlink_baseline_payload
from backend.app.config import get_settings
from backend.app.models.entities import (
    Astronaut,
    BaselineVersion,
    CrewMessage,
    Device,
    PersonalBaseline,
    Reminder,
    iso_utc,
    utcnow,
)

# Registered at startup by MQTTGateway (and mockable in tests)
_mqtt_publish_hook: Callable[[str, dict[str, Any], bool], bool] | None = None


def set_mqtt_publish_hook(hook: Callable[[str, dict[str, Any], bool], bool] | None) -> None:
    global _mqtt_publish_hook
    _mqtt_publish_hook = hook


def build_config_payload(db: Session, astronaut_id: str | None) -> dict[str, Any]:
    settings = get_settings()
    ast = db.get(Astronaut, astronaut_id) if astronaut_id else None
    safety_net = copy.deepcopy(DEFAULT_SAFETY_NET)
    if ast and isinstance(ast.safety_net_json, dict):
        for m, cfg in ast.safety_net_json.items():
            if isinstance(cfg, dict):
                safety_net.setdefault(m, {}).update(cfg)

    return {
        "astronaut_id": ast.astronaut_id if ast else None,
        "astronaut_name": ast.full_name if ast else None,
        "tz_offset_min": ast.tz_offset_min if ast else settings.TZ_OFFSET_MIN,
        "live_interval_ms": 1000,
        "history_batch_s": 60,
        "heartbeat_s": 30,
        "low_battery_pct": 20,
        "safety_net": safety_net,
    }


def build_approved_baseline_payload(db: Session, astronaut_id: str | None) -> dict[str, Any] | None:
    if not astronaut_id:
        return None
    pb = db.get(PersonalBaseline, astronaut_id)
    if pb is None or pb.current_version_id is None:
        return None
    ver = db.get(BaselineVersion, pb.current_version_id)
    if ver is None or ver.review_status != "approved":
        return None
    return build_downlink_baseline_payload(ver)


def build_reminders_snapshot_payload(db: Session, astronaut_id: str | None) -> dict[str, Any]:
    if not astronaut_id:
        return {"server_version": 0, "reminders": []}
    ast = db.get(Astronaut, astronaut_id)
    server_version = ast.reminder_version if ast else 1
    rows = db.scalars(
        select(Reminder)
        .where(
            Reminder.astronaut_id == astronaut_id,
            Reminder.status.in_(("scheduled", "due", "snoozed")),
        )
        .order_by(Reminder.due_at.asc())
    ).all()
    items = [
        {
            "reminder_id": r.reminder_id,
            "title": r.title,
            "category": r.category,
            "due_at": iso_utc(r.due_at),
            "status": r.status,
            "repeat": r.repeat,
            "repeat_interval_min": r.repeat_interval_min,
            "snooze_until": iso_utc(r.snooze_until),
            "notes": r.notes,
            "updated_at": iso_utc(r.updated_at),
        }
        for r in rows
    ]
    return {"server_version": server_version, "reminders": items}


def build_downlink_envelope(
    device: Device,
    msg_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    device.downlink_seq = (device.downlink_seq or 0) + 1
    seq = device.downlink_seq
    boot_tag = "srv00001"
    return {
        "v": 1,
        "type": msg_type,
        "msg_id": f"SRV-{device.device_id}:{boot_tag}:{seq}-{secrets.token_hex(2)}",
        "seq": seq,
        "device_id": device.device_id,
        "astronaut_id": device.astronaut_id,
        "ts_utc": iso_utc(utcnow()),
        "ts_ms": 0,
        "time_src": "ntp",
        "source": "server",
        "payload": payload,
    }


def publish_downlink_to_device(
    db: Session,
    device: Device,
    topic_suffix: str,
    msg_type: str,
    payload: dict[str, Any],
    retain: bool = False,
) -> bool:
    if _mqtt_publish_hook is None:
        return False
    envelope = build_downlink_envelope(device, msg_type, payload)
    topic = f"hw2/v1/devices/{device.device_id}/down/{topic_suffix}"
    return _mqtt_publish_hook(topic, envelope, retain)


def publish_downlink_to_astronaut(
    db: Session,
    astronaut_id: str | None,
    topic_suffix: str,
    msg_type: str,
    payload: dict[str, Any],
    retain: bool = False,
) -> int:
    if not astronaut_id:
        return 0
    devices = db.scalars(select(Device).where(Device.astronaut_id == astronaut_id)).all()
    delivered = 0
    for dev in devices:
        if publish_downlink_to_device(db, dev, topic_suffix, msg_type, payload, retain=retain):
            delivered += 1
    return delivered


def push_config_to_device(db: Session, device: Device) -> bool:
    cfg = build_config_payload(db, device.astronaut_id)
    return publish_downlink_to_device(db, device, "config", "config", cfg, retain=True)


def push_baseline_to_astronaut(db: Session, astronaut_id: str) -> int:
    b_payload = build_approved_baseline_payload(db, astronaut_id)
    if b_payload is None:
        return 0
    return publish_downlink_to_astronaut(db, astronaut_id, "baseline", "baseline", b_payload, retain=True)


def push_reminders_to_astronaut(db: Session, astronaut_id: str) -> int:
    snap = build_reminders_snapshot_payload(db, astronaut_id)
    return publish_downlink_to_astronaut(
        db, astronaut_id, "reminders", "reminders.snapshot", snap, retain=False
    )


def _format_wire_crew_message(msg: CrewMessage) -> dict[str, Any]:
    return {
        "message_id": msg.message_id,
        "from": msg.sender,
        "text": msg.text,
        "at": iso_utc(msg.created_at),
        "priority": msg.priority,
    }


def pop_undelivered_crew_messages(db: Session, astronaut_id: str | None) -> list[dict[str, Any]]:
    """Return pending messages; the wearable receipt envelope marks them delivered."""
    if not astronaut_id:
        return []
    rows = db.scalars(
        select(CrewMessage)
        .where(
            CrewMessage.astronaut_id == astronaut_id,
            CrewMessage.delivered_mqtt.is_(False),
            CrewMessage.lcd_received_at.is_(None),
        )
        .order_by(CrewMessage.created_at.asc())
        .limit(16)
    ).all()
    if not rows:
        return []
    payloads: list[dict[str, Any]] = []
    for m in rows:
        payloads.append(_format_wire_crew_message(m))
    return payloads


def build_recent_crew_messages_payload(
    db: Session, astronaut_id: str | None, limit: int = 8
) -> list[dict[str, Any]]:
    """Return unconfirmed crew messages oldest-first for HTTP sync."""
    if not astronaut_id:
        return []
    rows = list(
        db.scalars(
            select(CrewMessage)
            .where(
                CrewMessage.astronaut_id == astronaut_id,
                CrewMessage.delivered_mqtt.is_(False),
                CrewMessage.lcd_received_at.is_(None),
            )
            .order_by(CrewMessage.created_at.asc())
            .limit(limit)
        ).all()
    )
    payloads: list[dict[str, Any]] = []
    for m in rows:
        payloads.append(_format_wire_crew_message(m))
    return payloads
