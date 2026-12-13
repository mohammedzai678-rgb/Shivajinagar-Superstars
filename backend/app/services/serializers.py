"""Uniform JSON serialization for ORM entities across REST, WebSocket, and Sync."""
from __future__ import annotations

from typing import Any

from backend.app.models.entities import (
    AIConversation,
    Alert,
    Astronaut,
    AuditLog,
    CrewMessage,
    Device,
    DeviceHealth,
    MonitoringSession,
    Reminder,
    ReminderEvent,
    SOSEvent,
    SensorReading,
    User,
    iso_utc,
    utcnow,
)


_CONTACT_QUALITIES = frozenset(
    {"GOOD", "WARMUP", "IRREGULAR", "LOW_PERFUSION", "MOTION", "SATURATED"}
)


def contact_value_for_display(value: Any, quality: str | None) -> Any:
    """Expose a sensor value only when its quality explicitly indicates contact."""
    normalized_quality = str(quality or "").strip().upper()
    return value if normalized_quality in _CONTACT_QUALITIES else None


def serialize_user(u: User) -> dict[str, Any]:
    return {
        "id": u.id,
        "username": u.username,
        "full_name": u.full_name,
        "role": u.role,
        "astronaut_id": u.astronaut_id,
        "is_active": u.is_active,
        "created_at": iso_utc(u.created_at) or "",
    }


def serialize_astronaut(a: Astronaut, device: Device | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "astronaut_id": a.astronaut_id,
        "full_name": a.full_name,
        "call_sign": a.call_sign,
        "date_of_birth": a.date_of_birth,
        "mission": a.mission,
        "tz_offset_min": a.tz_offset_min,
        "share_ai_history": a.share_ai_history,
        "safety_net": a.safety_net_json,
        "created_at": iso_utc(a.created_at),
        "updated_at": iso_utc(a.updated_at),
    }
    if device is not None:
        data["assigned_device"] = serialize_device(device)
    else:
        data["assigned_device"] = None
    return data


def serialize_device(d: Device) -> dict[str, Any]:
    return {
        "device_id": d.device_id,
        "label": d.label,
        "astronaut_id": d.astronaut_id,
        "online": d.online,
        "monitoring": d.monitoring,
        "current_session_id": d.current_session_id,
        "last_seen_at": iso_utc(d.last_seen_at),
        "fw_version": d.fw_version,
        "battery_pct": d.battery_pct,
        "battery_mv": d.battery_mv,
        "battery_charging": d.battery_charging,
        "battery_valid": d.battery_valid,
        "rssi": d.rssi,
        "transport": d.transport,
        "time_src": d.time_src,
        "sensors": d.sensors_json or {},
        "outbox_depth": d.outbox_depth,
        "baseline_version": d.baseline_version,
        "created_at": iso_utc(d.created_at),
    }


def serialize_device_health(h: DeviceHealth) -> dict[str, Any]:
    return {
        "id": h.id,
        "device_id": h.device_id,
        "ts_utc": iso_utc(h.ts_utc),
        "online": h.online,
        "fw_version": h.fw_version,
        "uptime_s": h.uptime_s,
        "heap_free": h.heap_free,
        "rssi": h.rssi,
        "transport": h.transport,
        "battery_pct": h.battery_pct,
        "battery_mv": h.battery_mv,
        "battery_charging": h.battery_charging,
        "sensors": h.sensors_json or {},
        "time_src": h.time_src,
        "monitoring": h.monitoring,
        "session_id": h.session_id,
        "outbox_depth": h.outbox_depth,
        "baseline_version": h.baseline_version,
    }


def serialize_latest_reading(r: SensorReading) -> dict[str, Any]:
    now = utcnow()
    age_s = max(0.0, round((now - r.ts_utc).total_seconds(), 2))
    return {
        "astronaut_id": r.astronaut_id,
        "device_id": r.device_id,
        "session_id": r.session_id,
        "ts_utc": iso_utc(r.ts_utc),
        "age_s": age_s,
        "source": r.source,
        "simulated": r.source == "simulator",
        "time_src": r.time_src,
        "time_valid": r.time_valid,
        "overall": r.overall,
        "hr": {
            "v": r.hr_v,
            "q": r.hr_q,
            "state": r.hr_state,
            "z": r.hr_z,
            "reliable": r.hr_q == "GOOD" and r.hr_v is not None,
        },
        "spo2": {
            "v": contact_value_for_display(r.spo2_v, r.spo2_q),
            # Preserve the measured estimate for the quality-labelled trend only.
            # The clinical/current value remains gated by contact quality above.
            "trend_v": r.spo2_v,
            "q": r.spo2_q,
            "state": r.spo2_state,
            "z": contact_value_for_display(r.spo2_z, r.spo2_q),
            "calibrated": r.spo2_calibrated,
            "reliable": r.spo2_q == "GOOD" and r.spo2_v is not None,
        },
        "temp": {
            "v": contact_value_for_display(r.temp_v, r.temp_q),
            # A no-contact MAX30205 value is ambient/sensor temperature, not skin
            # temperature. Expose it separately so the graph can mark it honestly.
            "sensor_v": r.temp_v,
            "q": r.temp_q,
            "state": r.temp_state,
            "z": contact_value_for_display(r.temp_z, r.temp_q),
            "site": r.temp_site,
            "reliable": r.temp_q == "GOOD" and r.temp_v is not None,
        },
        "signal": {
            "pi_pct": r.ppg_pi,
            "ir_dc": r.ppg_ir_dc,
            "red_dc": r.ppg_red_dc,
        },
        "motion": {
            "activity": r.activity,
            "enmo_mg": r.enmo_mg,
            "gyro_dps": r.gyro_dps,
            "pitch": r.pitch,
            "roll": r.roll,
            "impact": r.impact,
            "still_s": r.still_s,
        },
        "battery_pct": r.battery_pct,
        "rssi": r.rssi,
    }


def serialize_session(s: MonitoringSession) -> dict[str, Any]:
    return {
        "session_id": s.session_id,
        "device_id": s.device_id,
        "astronaut_id": s.astronaut_id,
        "status": s.status,
        "started_at": iso_utc(s.started_at),
        "ended_at": iso_utc(s.ended_at),
        "samples_count": s.samples_count,
        "sensors_ok": s.sensors_ok_json or {},
        "source": s.source,
    }


def serialize_alert(a: Alert) -> dict[str, Any]:
    return {
        "alert_id": a.alert_id,
        "astronaut_id": a.astronaut_id,
        "device_id": a.device_id,
        "session_id": a.session_id,
        "metric": a.metric,
        "level": a.level,
        "previous_level": a.previous_level,
        "kind": a.kind,
        "status": a.status,
        "rule": a.rule,
        "value": a.value,
        "z": a.z_score,
        "baseline": a.baseline_json,
        "activity": a.activity,
        "quality": a.quality,
        "reason": a.reason,
        "source": a.source,
        "events_history": a.events_history_json or [],
        "started_at": iso_utc(a.started_at),
        "updated_at": iso_utc(a.updated_at),
        "resolved_at": iso_utc(a.resolved_at),
        "acknowledged_by": a.acknowledged_by,
        "acknowledged_at": iso_utc(a.acknowledged_at),
        "ack_note": a.ack_note,
        "review_classification": a.review_classification,
        "reviewed_by": a.reviewed_by,
        "reviewed_at": iso_utc(a.reviewed_at),
        "review_note": a.review_note,
    }


def serialize_sos(s: SOSEvent) -> dict[str, Any]:
    return {
        "event_id": s.event_id,
        "astronaut_id": s.astronaut_id,
        "device_id": s.device_id,
        "session_id": s.session_id,
        "status": s.status,
        "cancel_requested": s.cancel_requested,
        "trigger": s.trigger,
        "triggered_at": iso_utc(s.triggered_at),
        "received_at": iso_utc(s.received_at),
        "acknowledged_by": s.acknowledged_by,
        "acknowledged_at": iso_utc(s.acknowledged_at),
        "ack_note": s.ack_note,
        "resolved_by": s.resolved_by,
        "resolved_at": iso_utc(s.resolved_at),
        "resolution_note": s.resolution_note,
        "latest_vitals": s.latest_vitals_json,
        "motion": s.motion_json,
        "battery": s.battery_json,
        "source": s.source,
        "attempts": s.attempts,
        "status_history": s.status_history_json or [],
        "updated_at": iso_utc(s.updated_at),
    }


def serialize_reminder(r: Reminder) -> dict[str, Any]:
    return {
        "reminder_id": r.reminder_id,
        "astronaut_id": r.astronaut_id,
        "title": r.title,
        "category": r.category,
        "due_at": iso_utc(r.due_at),
        "status": r.status,
        "repeat": r.repeat,
        "repeat_interval_min": r.repeat_interval_min,
        "snooze_until": iso_utc(r.snooze_until),
        "notes": r.notes,
        "created_by": r.created_by,
        "created_at": iso_utc(r.created_at),
        "updated_at": iso_utc(r.updated_at),
    }


def serialize_reminder_event(ev: ReminderEvent) -> dict[str, Any]:
    return {
        "event_id": ev.event_id,
        "reminder_id": ev.reminder_id,
        "astronaut_id": ev.astronaut_id,
        "action": ev.action,
        "at": iso_utc(ev.at),
        "snooze_until": iso_utc(ev.snooze_until),
        "actor": ev.actor,
        "source": ev.source,
        "created_at": iso_utc(ev.created_at),
    }


def serialize_crew_message(m: CrewMessage) -> dict[str, Any]:
    return {
        "message_id": m.message_id,
        "astronaut_id": m.astronaut_id,
        "from": m.sender,
        "sender_user_id": m.sender_user_id,
        "text": m.text,
        "priority": m.priority,
        "delivered_mqtt": m.delivered_mqtt,
        "delivered_to_device": m.lcd_received_at is not None,
        "delivery_status": (
            "received" if m.lcd_received_at is not None
            else "legacy_unconfirmed" if m.delivered_mqtt
            else "queued"
        ),
        "lcd_received_at": iso_utc(m.lcd_received_at),
        "at": iso_utc(m.created_at),
        "created_at": iso_utc(m.created_at),
    }


def serialize_ai_conversation(c: AIConversation) -> dict[str, Any]:
    return {
        "id": c.id,
        "request_id": c.request_id,
        "astronaut_id": c.astronaut_id,
        "channel": c.channel,
        "question": c.question,
        "transcript": c.transcript,
        "answer": c.answer,
        "intent": c.intent,
        "data_facts": c.data_facts_json,
        "sources": c.sources_json,
        "model": c.model,
        "used_llm": c.used_llm,
        "latency_ms": c.latency_ms_json,
        "audio_url": f"/api/v1/assistant/audio/{c.audio_id}.wav" if c.audio_id else None,
        "created_at": iso_utc(c.created_at),
    }


def serialize_audit_log(log: AuditLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "actor": log.actor,
        "actor_role": log.actor_role,
        "action": log.action,
        "target_type": log.target_type,
        "target_id": log.target_id,
        "ip_address": log.ip_address,
        "details": log.details_json,
        "created_at": iso_utc(log.created_at),
    }
