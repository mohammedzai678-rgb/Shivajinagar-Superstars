"""Unified low-latency ingestion pipeline shared by MQTT and HTTP ``/device/telemetry``.

Enforces:
- Server-side re-derivation of ``astronaut_id`` from device assignment + mismatch auditing
- ``time_src == "uptime"`` invalid-timestamp flagging
- Idempotent deduplication by ``msg_id``, ``event_id``, and ``(device_id, ts_utc)``
- Reliable outbox ACK generation (including duplicate IDs so device outboxes drain)
- Episode-based alert state tracking on ``alert_id``
- SOS status lifecycle where ``cancel_requested`` never silently resolves an SOS
- Immediate WebSocket broadcasts + 90-second silence watchdog raising ``communication_lost``
"""
from __future__ import annotations

import logging
import math
import secrets
import time
import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.alerts.engine import DEFAULT_METRIC_PARAMS, MetricName, activity_to_group
from backend.app.baseline.engine import get_baseline_summary, quality_weight, recompute_baseline
from backend.app.config import get_settings
from backend.app.exceptions import AppError
from backend.app.models.entities import (
    Alert,
    Astronaut,
    CrewMessage,
    Device,
    DeviceHealth,
    IngestDedup,
    MonitoringSession,
    BaselineVersion,
    PersonalBaseline,
    Reminder,
    ReminderEvent,
    SOSEvent,
    SensorReading,
    iso_utc,
    parse_iso_utc,
    utcnow,
)
from backend.app.schemas.api import ProtocolEnvelope
from backend.app.services.assistant_service import ask_assistant
from backend.app.services.audit import record_audit, record_mission_log
from backend.app.services.downlink import (
    build_approved_baseline_payload,
    build_config_payload,
    build_reminders_snapshot_payload,
    pop_undelivered_crew_messages,
    publish_downlink_to_device,
    push_reminders_to_astronaut,
)
from backend.app.services.serializers import (
    serialize_alert,
    serialize_crew_message,
    serialize_device,
    serialize_reminder,
    serialize_session,
    serialize_sos,
)
from backend.app.services.ws_hub import ws_hub

logger = logging.getLogger("hw2.ingestion")

RELIABLE_TYPES = {
    "vitals.history",
    "session.event",
    "alert.event",
    "sos.event",
    "reminder.event",
    "crew.message.ack",
}

_last_auto_baseline_mono: dict[str, float] = {}
AUTO_BASELINE_MIN_INTERVAL_S = 2.5


def _mark_dedup(db: Session, key: str, device_id: str, msg_type: str) -> bool:
    """Return True if already seen (duplicate), False if newly recorded."""
    existing = db.get(IngestDedup, key)
    if existing is not None:
        return True
    db.add(
        IngestDedup(
            dedup_key=key,
            device_id=device_id,
            msg_type=msg_type,
            received_at=utcnow(),
        )
    )
    db.flush()
    return False


def _finite_float(value: Any) -> float | None:
    """Convert an optional sensor value while rejecting NaN and infinity."""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _reading_z_score(
    db: Session,
    astronaut_id: str | None,
    metric: MetricName,
    value: float | None,
    quality: str,
    activity: str,
    supplied_z: Any = None,
) -> float | None:
    """Keep the wearable z-score or derive it from the approved stored baseline."""
    if value is None or quality != "GOOD" or quality_weight(metric, quality, value) <= 0.0:
        return None
    score = _finite_float(supplied_z)
    if score is not None:
        return score
    if not astronaut_id:
        return None

    personal = db.get(PersonalBaseline, astronaut_id)
    if personal is None or personal.current_version_id is None:
        return None
    baseline = db.get(BaselineVersion, personal.current_version_id)
    if baseline is None or baseline.review_status != "approved":
        return None

    group = activity_to_group(activity)
    metric_entries = (baseline.metrics_json or {}).get(metric)
    if not isinstance(metric_entries, dict):
        return None
    entry = metric_entries.get(group)
    if not isinstance(entry, dict) or entry.get("center") is None or entry.get("scale") is None:
        return None
    try:
        center = float(entry["center"])
        scale = max(float(entry["scale"]), DEFAULT_METRIC_PARAMS[metric].scale_floor)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(center) or not math.isfinite(scale):
        return None
    return round((value - center) / scale, 3)


def _raise_comm_lost_alert(db: Session, device: Device, now: datetime) -> Alert | None:
    if not device.monitoring or device.comm_lost_alert_id:
        return None
    ts_compact = now.strftime("%Y%m%dT%H%M%SZ")
    alert_id = f"ALR-SRV-{device.device_id}-{ts_compact}-system-{secrets.token_hex(2)}"
    reason = f"Communication lost with wearable {device.device_id} while monitoring session was active"
    al = Alert(
        alert_id=alert_id,
        astronaut_id=device.astronaut_id,
        device_id=device.device_id,
        session_id=device.current_session_id,
        metric="system",
        level="AMBER",
        previous_level="GREEN",
        kind="raised",
        status="open",
        rule="communication_lost",
        value=None,
        z_score=None,
        baseline_json=None,
        activity=None,
        quality="DISCONNECTED",
        reason=reason,
        source="server",
        events_history_json=[
            {"kind": "raised", "level": "AMBER", "reason": reason, "at": iso_utc(now)}
        ],
        started_at=now,
        updated_at=now,
    )
    db.add(al)
    device.comm_lost_alert_id = alert_id
    record_mission_log(
        db,
        category="comms",
        severity="warning",
        astronaut_id=device.astronaut_id,
        summary=reason,
        details={"device_id": device.device_id, "alert_id": alert_id},
    )
    return al


def _resolve_comm_lost_alert(db: Session, device: Device, now: datetime) -> Alert | None:
    if not device.comm_lost_alert_id:
        return None
    al = db.get(Alert, device.comm_lost_alert_id)
    device.comm_lost_alert_id = None
    if al is None or al.status == "resolved":
        return None
    prev_lvl = al.level
    al.previous_level = prev_lvl
    al.kind = "resolved"
    al.status = "resolved"
    al.resolved_at = now
    al.updated_at = now
    history = list(al.events_history_json or [])
    history.append(
        {
            "kind": "resolved",
            "level": "GREEN",
            "reason": f"Telemetry resumed from wearable {device.device_id}",
            "at": iso_utc(now),
        }
    )
    al.events_history_json = history
    return al


def process_device_envelopes(
    db: Session,
    authenticated_device: Device,
    raw_envelopes: list[dict[str, Any]],
    via_mqtt: bool = False,
) -> dict[str, list[str]]:
    """Process one or more protocol envelopes from an authenticated device."""
    msg_ids: list[str] = []
    event_ids: list[str] = []
    duplicates: list[str] = []
    ws_queue: list[tuple[str, dict[str, Any], str | None, str | None, str | None, str]] = []
    touched_astronauts: set[str] = set()

    now = utcnow()

    for raw_env in raw_envelopes:
        env = ProtocolEnvelope.model_validate(raw_env)
        if env.v != 1:
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                f"Unsupported protocol version v={env.v}; expected v=1.",
                code="unsupported_protocol_version",
            )
        if env.device_id != authenticated_device.device_id:
            record_audit(
                db,
                actor=f"device:{authenticated_device.device_id}",
                actor_role="device",
                action="device_id_spoof_attempt",
                target_type="device",
                target_id=env.device_id,
                details={"msg_id": env.msg_id},
            )
            db.commit()
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Envelope device_id does not match authenticated device.",
                code="device_id_mismatch",
            )

        # Always re-derive astronaut_id from server assignment table (PROTOCOL.md §4)
        astronaut_id = authenticated_device.astronaut_id
        if env.astronaut_id is not None and env.astronaut_id != astronaut_id:
            record_audit(
                db,
                actor=f"device:{authenticated_device.device_id}",
                actor_role="device",
                action="device_assignment_mismatch",
                target_type="device",
                target_id=authenticated_device.device_id,
                details={
                    "claimed_astronaut_id": env.astronaut_id,
                    "assigned_astronaut_id": astronaut_id,
                    "msg_id": env.msg_id,
                },
            )

        ts_dt = parse_iso_utc(env.ts_utc)
        time_valid = env.time_src != "uptime"
        p = env.payload

        # Check Last Will offline status before marking online
        is_lwt_offline = env.type == "device.status" and p.get("online") is False
        if is_lwt_offline:
            authenticated_device.online = False
            authenticated_device.updated_at = now
            comm_al = _raise_comm_lost_alert(db, authenticated_device, now)
            ws_queue.append(
                (
                    "device.status",
                    serialize_device(authenticated_device),
                    astronaut_id,
                    authenticated_device.device_id,
                    iso_utc(now),
                    env.source,
                )
            )
            if comm_al is not None:
                ws_queue.append(
                    (
                        "alert",
                        serialize_alert(comm_al),
                        astronaut_id,
                        authenticated_device.device_id,
                        iso_utc(now),
                        "server",
                    )
                )
            msg_ids.append(env.msg_id)
            continue

        # Device is alive
        authenticated_device.online = True
        authenticated_device.last_seen_at = now
        authenticated_device.time_src = env.time_src
        authenticated_device.updated_at = now
        resolved_comm = _resolve_comm_lost_alert(db, authenticated_device, now)
        if resolved_comm is not None:
            ws_queue.append(
                (
                    "alert",
                    serialize_alert(resolved_comm),
                    astronaut_id,
                    authenticated_device.device_id,
                    iso_utc(now),
                    "server",
                )
            )

        # Deduplicate msg_id
        is_dup_msg = _mark_dedup(db, f"msg:{env.msg_id}", env.device_id, env.type)
        msg_ids.append(env.msg_id)
        if is_dup_msg:
            duplicates.append(env.msg_id)
            if env.type in ("sos.event", "reminder.event") and p.get("event_id"):
                ev_id = str(p["event_id"])
                event_ids.append(ev_id)
                if ev_id not in duplicates:
                    duplicates.append(ev_id)
                if env.type == "sos.event":
                    existing_sos = db.get(SOSEvent, ev_id)
                    if existing_sos is not None:
                        existing_sos.attempts += 1
            continue

        # Dispatch by message type
        if env.type == "vitals.live":
            has_touch = _ingest_vitals_live(db, authenticated_device, astronaut_id, env, ts_dt, time_valid, now)
            if has_touch and astronaut_id and env.source != "simulator" and time_valid:
                touched_astronauts.add(astronaut_id)
            ws_queue.append(
                (
                    "vitals.live",
                    p,
                    astronaut_id,
                    env.device_id,
                    env.ts_utc,
                    env.source,
                )
            )

        elif env.type == "vitals.history":
            has_touch = _ingest_vitals_history(db, authenticated_device, astronaut_id, env, time_valid, now)
            if has_touch and astronaut_id and env.source != "simulator" and time_valid:
                touched_astronauts.add(astronaut_id)

        elif env.type == "device.status":
            _ingest_device_status(db, authenticated_device, env, ts_dt, now)
            ws_queue.append(
                (
                    "device.status",
                    serialize_device(authenticated_device),
                    astronaut_id,
                    env.device_id,
                    env.ts_utc,
                    env.source,
                )
            )

        elif env.type == "session.event":
            sess = _ingest_session_event(db, authenticated_device, astronaut_id, env, ts_dt, now)
            ws_queue.append(
                (
                    "session",
                    serialize_session(sess),
                    astronaut_id,
                    env.device_id,
                    env.ts_utc,
                    env.source,
                )
            )

        elif env.type == "sync.request":
            _handle_sync_request(db, authenticated_device)

        elif env.type == "alert.event":
            al = _ingest_alert_event(db, authenticated_device, astronaut_id, env, ts_dt, now)
            ws_queue.append(
                (
                    "alert",
                    serialize_alert(al),
                    astronaut_id,
                    env.device_id,
                    env.ts_utc,
                    env.source,
                )
            )

        elif env.type == "sos.event":
            ev_id, is_dup_sos, sos_row = _ingest_sos_event(
                db, authenticated_device, astronaut_id, env, ts_dt, now
            )
            event_ids.append(ev_id)
            if is_dup_sos:
                if ev_id not in duplicates:
                    duplicates.append(ev_id)
            else:
                ws_queue.append(
                    (
                        "sos",
                        serialize_sos(sos_row),
                        astronaut_id,
                        env.device_id,
                        env.ts_utc,
                        env.source,
                    )
                )

        elif env.type == "reminder.event":
            ev_id, is_dup_rem, rem_row = _ingest_reminder_event(
                db, authenticated_device, astronaut_id, env, ts_dt, now
            )
            event_ids.append(ev_id)
            if is_dup_rem:
                if ev_id not in duplicates:
                    duplicates.append(ev_id)
            elif rem_row is not None:
                ws_queue.append(
                    (
                        "reminder",
                        serialize_reminder(rem_row),
                        astronaut_id,
                        env.device_id,
                        env.ts_utc,
                        env.source,
                    )
                )

        elif env.type == "crew.message.ack":
            message_id = str(p.get("message_id") or "").strip()
            crew_message = db.get(CrewMessage, message_id) if message_id else None
            if crew_message is not None and crew_message.astronaut_id == astronaut_id:
                if crew_message.lcd_received_at is None:
                    crew_message.delivered_mqtt = True
                    crew_message.lcd_received_at = now
                    ws_queue.append(
                        (
                            "message",
                            serialize_crew_message(crew_message),
                            astronaut_id,
                            authenticated_device.device_id,
                            env.ts_utc,
                            "device",
                        )
                    )

        elif env.type == "assistant.request":
            _handle_device_assistant_mqtt(db, authenticated_device, astronaut_id, p)

        else:
            raise AppError(
                status.HTTP_400_BAD_REQUEST,
                f"Unknown protocol message type '{env.type}'.",
                code="unknown_message_type",
            )

    db.commit()

    # Automatically start/advance quality-weighted baseline learning as soon as a sensor is touched
    now_mono = time.monotonic()
    for touched_ast_id in touched_astronauts:
        last_mono = _last_auto_baseline_mono.get(touched_ast_id, 0.0)
        if now_mono - last_mono >= AUTO_BASELINE_MIN_INTERVAL_S:
            _last_auto_baseline_mono[touched_ast_id] = now_mono
            try:
                ver = recompute_baseline(
                    db,
                    astronaut_id=touched_ast_id,
                    allow_minor_auto_approve=True,
                    in_place_learning=True,
                )
                if ver.review_status == "approved":
                    from backend.app.services.downlink import push_baseline_to_astronaut

                    push_baseline_to_astronaut(db, touched_ast_id)
                    db.commit()
                b_summary = get_baseline_summary(db, touched_ast_id)
                ws_queue.append(("baseline", b_summary, touched_ast_id, authenticated_device.device_id, iso_utc(now), "server"))
            except Exception as exc:
                db.rollback()
                logger.warning("Auto baseline learning error for %s: %s", touched_ast_id, exc)

    ack_payload = {
        "msg_ids": msg_ids,
        "event_ids": event_ids,
        "duplicates": duplicates,
    }

    if via_mqtt:
        # Publish down/ack whenever at least one reliable message or event was received
        needs_ack = any(
            raw.get("type") in RELIABLE_TYPES for raw in raw_envelopes if isinstance(raw, dict)
        )
        if needs_ack:
            publish_downlink_to_device(
                db, authenticated_device, "ack", "ack", ack_payload, retain=False
            )
            db.commit()

    for msg_type, data, ast_id, dev_id, ts_str, src in ws_queue:
        ws_hub.broadcast_from_thread(
            msg_type=msg_type,
            data=data,
            astronaut_id=ast_id,
            device_id=dev_id,
            ts_utc=ts_str,
            source=src,
        )

    return ack_payload


def _ingest_vitals_live(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    env: ProtocolEnvelope,
    ts_dt: datetime,
    time_valid: bool,
    now: datetime,
) -> bool:
    p = env.payload
    batt = p.get("battery") or {}
    _apply_battery_telemetry(device, batt)
    if p.get("rssi") is not None:
        device.rssi = int(p["rssi"])

    session_id = p.get("session_id")
    if session_id:
        device.monitoring = True
        device.current_session_id = str(session_id)

    # Deduplicate on (device_id, ts_utc)
    exists = db.scalar(
        select(SensorReading.id).where(
            SensorReading.device_id == device.device_id,
            SensorReading.ts_utc == ts_dt,
        )
    )
    if exists is not None:
        return False

    hr = p.get("hr") or {}
    spo2 = p.get("spo2") or {}
    temp = p.get("temp") or {}
    motion = p.get("motion") or {}
    ppg = p.get("ppg") or {}

    hr_q = str(hr.get("q", "INVALID")).upper()
    spo2_q = str(spo2.get("q", "INVALID")).upper()
    temp_q = str(temp.get("q", "INVALID")).upper()

    # Store sensor values even when quality is degraded so operators can inspect
    # what the hardware measured. Quality gates z-scores, alerts, and baselines.
    hr_val = _finite_float(hr.get("v"))
    spo2_val = _finite_float(spo2.get("v"))
    temp_val = _finite_float(temp.get("v"))
    activity = str(motion.get("activity", "UNKNOWN"))
    hr_z = _reading_z_score(db, astronaut_id, "hr", hr_val, hr_q, activity, hr.get("z"))
    spo2_z = _reading_z_score(db, astronaut_id, "spo2", spo2_val, spo2_q, activity, spo2.get("z"))
    temp_z = _reading_z_score(db, astronaut_id, "temp", temp_val, temp_q, activity, temp.get("z"))

    reading = SensorReading(
        device_id=device.device_id,
        astronaut_id=astronaut_id,
        session_id=session_id,
        ts_utc=ts_dt,
        ts_ms=env.ts_ms,
        hr_v=hr_val,
        hr_q=hr_q,
        hr_state=str(hr.get("state", "UNRELIABLE")),
        hr_z=hr_z,
        spo2_v=spo2_val,
        spo2_q=spo2_q,
        spo2_state=str(spo2.get("state", "UNRELIABLE")),
        spo2_z=spo2_z,
        spo2_calibrated=bool(spo2.get("calibrated", False)),
        temp_v=temp_val,
        temp_q=temp_q,
        temp_state=str(temp.get("state", "UNRELIABLE")),
        temp_z=temp_z,
        temp_site=str(temp.get("site", "skin")),
        activity=activity,
        enmo_mg=float(motion["enmo_mg"]) if motion.get("enmo_mg") is not None else None,
        gyro_dps=float(motion["gyro_dps"]) if motion.get("gyro_dps") is not None else None,
        pitch=float(motion["pitch"]) if motion.get("pitch") is not None else None,
        roll=float(motion["roll"]) if motion.get("roll") is not None else None,
        impact=bool(motion.get("impact", False)),
        still_s=int(motion["still_s"]) if motion.get("still_s") is not None else None,
        ppg_pi=float(ppg["pi"]) if ppg.get("pi") is not None else None,
        ppg_ir_dc=int(ppg["ir_dc"]) if ppg.get("ir_dc") is not None else None,
        ppg_red_dc=int(ppg["red_dc"]) if ppg.get("red_dc") is not None else None,
        overall=str(p.get("overall", "UNRELIABLE")),
        battery_pct=None if device.battery_valid is False else device.battery_pct,
        rssi=device.rssi,
        acq_lat_ms=int(p["acq_lat_ms"]) if p.get("acq_lat_ms") is not None else None,
        source=env.source,
        time_src=env.time_src,
        time_valid=time_valid,
        sync_status="live",
        received_at=now,
    )
    try:
        with db.begin_nested():
            db.add(reading)
            db.flush()
    except IntegrityError:
        return False

    if session_id:
        sess = db.get(MonitoringSession, str(session_id))
        if sess is not None:
            sess.samples_count += 1
            sess.updated_at = now

    return (
        quality_weight("hr", hr_q, hr_val) > 0.0
        or quality_weight("spo2", spo2_q, spo2_val) > 0.0
        or quality_weight("temp", temp_q, temp_val) > 0.0
    )


def _ingest_vitals_history(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    env: ProtocolEnvelope,
    time_valid: bool,
    now: datetime,
) -> bool:
    p = env.payload
    session_id = p.get("session_id")
    records = p.get("records") or []
    if not isinstance(records, list) or not records:
        return False

    parsed_items: list[tuple[datetime, dict[str, Any]]] = []
    seen_ts: set[datetime] = set()
    for rec in records:
        if not isinstance(rec, dict) or not rec.get("ts_utc"):
            continue
        r_ts = parse_iso_utc(str(rec["ts_utc"]))
        if r_ts in seen_ts:
            continue
        seen_ts.add(r_ts)
        parsed_items.append((r_ts, rec))

    if not parsed_items:
        return False

    min_ts = min(t for t, _ in parsed_items)
    max_ts = max(t for t, _ in parsed_items)
    existing_ts = set(
        db.scalars(
            select(SensorReading.ts_utc).where(
                SensorReading.device_id == device.device_id,
                SensorReading.ts_utc >= min_ts,
                SensorReading.ts_utc <= max_ts,
            )
        ).all()
    )

    inserted = 0
    any_touched = False
    for r_ts, rec in parsed_items:
        if r_ts in existing_ts:
            continue
        hr_q = str(rec.get("hr_q", "GOOD" if rec.get("hr") is not None else "INVALID")).upper()
        spo2_q = str(rec.get("spo2_q", "GOOD" if rec.get("spo2") is not None else "INVALID")).upper()
        temp_q = str(rec.get("temp_q", "GOOD" if rec.get("temp") is not None else "INVALID")).upper()
        # Preserve observed values alongside quality flags; analytics still exclude
        # any reading that does not pass the GOOD-quality gate.
        hr_val = _finite_float(rec.get("hr"))
        spo2_val = _finite_float(rec.get("spo2"))
        temp_val = _finite_float(rec.get("temp"))
        activity = str(rec.get("activity", "UNKNOWN"))
        hr_z = _reading_z_score(db, astronaut_id, "hr", hr_val, hr_q, activity, rec.get("hr_z", rec.get("hr_z_score")))
        spo2_z = _reading_z_score(db, astronaut_id, "spo2", spo2_val, spo2_q, activity, rec.get("spo2_z", rec.get("spo2_z_score")))
        temp_z = _reading_z_score(db, astronaut_id, "temp", temp_val, temp_q, activity, rec.get("temp_z", rec.get("temp_z_score")))
        if (
            quality_weight("hr", hr_q, hr_val) > 0.0
            or quality_weight("spo2", spo2_q, spo2_val) > 0.0
            or quality_weight("temp", temp_q, temp_val) > 0.0
        ):
            any_touched = True
        overall = str(rec.get("overall", "GREEN"))
        row = SensorReading(
            device_id=device.device_id,
            astronaut_id=astronaut_id,
            session_id=session_id,
            ts_utc=r_ts,
            ts_ms=None,
            hr_v=hr_val,
            hr_q=hr_q,
            hr_state="GREEN" if hr_q == "GOOD" else "UNRELIABLE",
            hr_z=hr_z,
            spo2_v=spo2_val,
            spo2_q=spo2_q,
            spo2_state="GREEN" if spo2_q == "GOOD" else "UNRELIABLE",
            spo2_z=spo2_z,
            temp_v=temp_val,
            temp_q=temp_q,
            temp_state="GREEN" if temp_q == "GOOD" else "UNRELIABLE",
            temp_z=temp_z,
            activity=activity,
            enmo_mg=float(rec["enmo_mg"]) if rec.get("enmo_mg") is not None else None,
            overall=overall,
            source=env.source,
            time_src=env.time_src,
            time_valid=time_valid,
            sync_status="backfilled",
            received_at=now,
        )
        db.add(row)
        inserted += 1

    db.flush()
    if session_id and inserted > 0:
        sess = db.get(MonitoringSession, str(session_id))
        if sess is not None:
            sess.samples_count += inserted
            sess.updated_at = now
    return any_touched


def _ingest_device_status(
    db: Session,
    device: Device,
    env: ProtocolEnvelope,
    ts_dt: datetime,
    now: datetime,
) -> None:
    p = env.payload
    device.online = bool(p.get("online", True))
    if p.get("fw_version") is not None:
        device.fw_version = str(p["fw_version"])
    if p.get("rssi") is not None:
        device.rssi = int(p["rssi"])
    if p.get("transport") is not None:
        device.transport = str(p["transport"])
    batt = p.get("battery") or {}
    _apply_battery_telemetry(device, batt)
    if isinstance(p.get("sensors"), dict):
        device.sensors_json = p["sensors"]
    if p.get("time_src") is not None:
        device.time_src = str(p["time_src"])
    if p.get("monitoring") is not None:
        device.monitoring = bool(p["monitoring"])
    if "session_id" in p:
        device.current_session_id = str(p["session_id"]) if p["session_id"] else None
    if p.get("outbox_depth") is not None:
        device.outbox_depth = int(p["outbox_depth"])
    if p.get("baseline_version") is not None:
        device.baseline_version = int(p["baseline_version"])
    device.updated_at = now

    dh = DeviceHealth(
        device_id=device.device_id,
        ts_utc=ts_dt,
        online=device.online,
        fw_version=device.fw_version,
        uptime_s=int(p["uptime_s"]) if p.get("uptime_s") is not None else None,
        heap_free=int(p["heap_free"]) if p.get("heap_free") is not None else None,
        rssi=device.rssi,
        transport=device.transport,
        battery_pct=device.battery_pct,
        battery_mv=device.battery_mv,
        battery_charging=device.battery_charging,
        sensors_json=device.sensors_json,
        time_src=device.time_src,
        monitoring=device.monitoring,
        session_id=device.current_session_id,
        outbox_depth=device.outbox_depth,
        baseline_version=device.baseline_version,
    )
    db.add(dh)
    db.flush()


def _apply_battery_telemetry(device: Device, battery: Any) -> None:
    if not isinstance(battery, dict):
        return
    if "valid" in battery:
        device.battery_valid = bool(battery["valid"])
    if device.battery_valid is False:
        # Clear stale LiPo values when the firmware reports no valid cell reading.
        device.battery_pct = None
        device.battery_mv = None
        device.battery_charging = None
        return
    if battery.get("pct") is not None:
        device.battery_pct = int(battery["pct"])
    if battery.get("mv") is not None:
        device.battery_mv = int(battery["mv"])
    if battery.get("charging") is not None:
        device.battery_charging = bool(battery["charging"])


def _ingest_session_event(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    env: ProtocolEnvelope,
    ts_dt: datetime,
    now: datetime,
) -> MonitoringSession:
    p = env.payload
    session_id = str(p["session_id"])
    action = str(p.get("action", "start"))
    at_dt = parse_iso_utc(p["at"]) if p.get("at") else ts_dt

    sess = db.get(MonitoringSession, session_id)
    if action == "start":
        if sess is None:
            sess = MonitoringSession(
                session_id=session_id,
                device_id=device.device_id,
                astronaut_id=astronaut_id,
                status="active",
                started_at=at_dt,
                sensors_ok_json=p.get("sensors_ok"),
                source=env.source,
                created_at=now,
                updated_at=now,
            )
            db.add(sess)
        device.monitoring = True
        device.current_session_id = session_id
        record_mission_log(
            db,
            category="session",
            astronaut_id=astronaut_id,
            summary=f"Monitoring session {session_id} started on {device.device_id}",
        )
    else:
        if sess is None:
            sess = MonitoringSession(
                session_id=session_id,
                device_id=device.device_id,
                astronaut_id=astronaut_id,
                status="completed",
                started_at=at_dt,
                ended_at=at_dt,
                samples_count=int(p.get("samples", 0)),
                source=env.source,
                created_at=now,
                updated_at=now,
            )
            db.add(sess)
        else:
            sess.status = "completed"
            sess.ended_at = at_dt
            if p.get("samples") is not None:
                sess.samples_count = max(sess.samples_count, int(p["samples"]))
            sess.updated_at = now
        device.monitoring = False
        if device.current_session_id == session_id:
            device.current_session_id = None
        record_mission_log(
            db,
            category="session",
            astronaut_id=astronaut_id,
            summary=f"Monitoring session {session_id} stopped ({sess.samples_count} samples)",
        )
    db.flush()
    return sess


def _handle_sync_request(db: Session, device: Device) -> None:
    now_str = iso_utc(utcnow())
    publish_downlink_to_device(db, device, "time", "time", {"utc": now_str}, retain=False)
    cfg = build_config_payload(db, device.astronaut_id)
    publish_downlink_to_device(db, device, "config", "config", cfg, retain=True)
    b_payload = build_approved_baseline_payload(db, device.astronaut_id)
    if b_payload is not None:
        publish_downlink_to_device(db, device, "baseline", "baseline", b_payload, retain=True)
    snap = build_reminders_snapshot_payload(db, device.astronaut_id)
    publish_downlink_to_device(db, device, "reminders", "reminders.snapshot", snap, retain=False)
    for crew_message in pop_undelivered_crew_messages(db, device.astronaut_id):
        publish_downlink_to_device(db, device, "message", "crew.message", crew_message, retain=False)


def _ingest_alert_event(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    env: ProtocolEnvelope,
    ts_dt: datetime,
    now: datetime,
) -> Alert:
    p = env.payload
    alert_id = str(p["alert_id"])
    kind = str(p.get("kind", "raised"))
    level = str(p.get("level", "AMBER"))
    metric = str(p.get("metric", "hr"))
    rule = str(p.get("rule", "baseline_deviation"))
    reason = str(p.get("reason", f"{metric} {level} ({rule})"))
    started_dt = parse_iso_utc(p["started_at"]) if p.get("started_at") else ts_dt

    event_entry = {
        "kind": kind,
        "level": level,
        "previous_level": p.get("previous_level"),
        "value": p.get("value"),
        "z": p.get("z"),
        "rule": rule,
        "reason": reason,
        "at": env.ts_utc,
    }

    al = db.get(Alert, alert_id)
    if al is None:
        al = Alert(
            alert_id=alert_id,
            astronaut_id=astronaut_id,
            device_id=device.device_id,
            session_id=p.get("session_id"),
            metric=metric,
            level="AMBER" if (kind == "resolved" and level == "GREEN") else level,
            previous_level=p.get("previous_level"),
            kind=kind,
            status="resolved" if kind == "resolved" else "open",
            rule=rule,
            value=float(p["value"]) if p.get("value") is not None else None,
            z_score=float(p["z"]) if p.get("z") is not None else None,
            baseline_json=p.get("baseline"),
            activity=p.get("activity"),
            quality=p.get("quality"),
            reason=reason,
            source=env.source,
            events_history_json=[event_entry],
            started_at=started_dt,
            updated_at=now,
            resolved_at=ts_dt if kind == "resolved" else None,
        )
        db.add(al)
    else:
        al.kind = kind
        al.previous_level = p.get("previous_level", al.level)
        if kind != "resolved":
            al.level = level
        if p.get("value") is not None:
            al.value = float(p["value"])
        if p.get("z") is not None:
            al.z_score = float(p["z"])
        al.rule = rule
        al.reason = reason
        al.updated_at = now
        if kind == "resolved":
            al.status = "resolved"
            al.resolved_at = ts_dt
        elif al.status == "resolved":
            al.status = "open"
            al.resolved_at = None
        history = list(al.events_history_json or [])
        history.append(event_entry)
        al.events_history_json = history

    if level == "RED" and kind in ("raised", "escalated"):
        record_mission_log(
            db,
            category="alert",
            severity="critical",
            astronaut_id=astronaut_id,
            summary=f"RED alert {alert_id} ({metric}): {reason}",
            details={"alert_id": alert_id, "rule": rule},
        )
    db.flush()
    return al


def _ingest_sos_event(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    env: ProtocolEnvelope,
    ts_dt: datetime,
    now: datetime,
) -> tuple[str, bool, SOSEvent]:
    p = env.payload
    event_id = str(p["event_id"])
    incoming_status = str(p.get("status", "active"))
    triggered_dt = parse_iso_utc(p["triggered_at"]) if p.get("triggered_at") else ts_dt

    sos = db.get(SOSEvent, event_id)
    if sos is not None:
        # Check if astronaut sent cancel_requested after transmission (PROTOCOL.md §5, §6.6)
        if incoming_status == "cancel_requested" and not sos.cancel_requested:
            sos.cancel_requested = True
            if sos.status != "resolved":
                sos.status = "cancel_requested"
            hist = list(sos.status_history_json or [])
            hist.append(
                {
                    "status": "cancel_requested",
                    "by": astronaut_id or f"device:{device.device_id}",
                    "note": "Astronaut requested cancellation from wearable; stays open until operator resolves",
                    "at": env.ts_utc,
                }
            )
            sos.status_history_json = hist
            sos.updated_at = now
            record_audit(
                db,
                actor=f"device:{device.device_id}",
                actor_role="device",
                action="sos_cancel_requested",
                target_type="sos",
                target_id=event_id,
                details={"astronaut_id": astronaut_id},
            )
            db.flush()
            return event_id, False, sos

        sos.attempts += 1
        db.flush()
        return event_id, True, sos

    init_status = "cancel_requested" if incoming_status == "cancel_requested" else "received"
    history = [
        {
            "status": "active",
            "by": astronaut_id or f"device:{device.device_id}",
            "note": f"Triggered via {p.get('trigger', 'button')}",
            "at": iso_utc(triggered_dt),
        },
        {
            "status": init_status,
            "by": "server",
            "note": "Stored by base server",
            "at": iso_utc(now),
        },
    ]
    sos = SOSEvent(
        event_id=event_id,
        astronaut_id=astronaut_id,
        device_id=device.device_id,
        session_id=p.get("session_id"),
        status=init_status,
        cancel_requested=(incoming_status == "cancel_requested"),
        trigger=str(p.get("trigger", "button")),
        triggered_at=triggered_dt,
        received_at=now,
        latest_vitals_json=p.get("latest_vitals"),
        motion_json=p.get("motion"),
        battery_json=p.get("battery"),
        source=env.source,
        attempts=int(p.get("attempt", 1)),
        status_history_json=history,
        updated_at=now,
    )
    db.add(sos)
    db.flush()

    record_audit(
        db,
        actor=f"device:{device.device_id}",
        actor_role="device",
        action="sos_triggered",
        target_type="sos",
        target_id=event_id,
        details={"astronaut_id": astronaut_id, "trigger": sos.trigger},
    )
    record_mission_log(
        db,
        category="sos",
        severity="critical",
        astronaut_id=astronaut_id,
        summary=f"EMERGENCY SOS {event_id} received from {device.device_id} (trigger={sos.trigger})",
    )
    publish_downlink_to_device(
        db,
        device,
        "sos",
        "sos.status",
        {"event_id": event_id, "status": "received", "by": "server", "note": "SOS received by Mission Control", "at": iso_utc(now)},
        retain=False,
    )
    return event_id, False, sos


def _ingest_reminder_event(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    env: ProtocolEnvelope,
    ts_dt: datetime,
    now: datetime,
) -> tuple[str, bool, Reminder | None]:
    p = env.payload
    event_id = str(p.get("event_id") or uuid.uuid4())
    reminder_id = str(p.get("reminder_id") or (p.get("reminder") or {}).get("reminder_id") or uuid.uuid4())
    action = str(p.get("action", "updated"))
    at_dt = parse_iso_utc(p["at"]) if p.get("at") else ts_dt
    snooze_dt = parse_iso_utc(p["snooze_until"]) if p.get("snooze_until") else None

    if not astronaut_id:
        return event_id, False, None

    if db.get(ReminderEvent, event_id) is not None or _mark_dedup(db, f"evt:{event_id}", device.device_id, "reminder.event"):
        return event_id, True, db.get(Reminder, reminder_id)

    rem = db.get(Reminder, reminder_id)
    rem_data = p.get("reminder") or {}
    if rem is None:
        due_dt = parse_iso_utc(rem_data["due_at"]) if rem_data.get("due_at") else at_dt
        rem = Reminder(
            reminder_id=reminder_id,
            astronaut_id=astronaut_id,
            title=str(rem_data.get("title", "Watch Reminder")),
            category=str(rem_data.get("category", "custom")),
            due_at=due_dt,
            status="scheduled",
            repeat=str(rem_data.get("repeat", "none")),
            repeat_interval_min=int(rem_data.get("repeat_interval_min", 0)),
            notes=str(rem_data.get("notes", "")),
            created_by=str(rem_data.get("created_by", f"device:{device.device_id}")),
            created_at=now,
            updated_at=now,
        )
        db.add(rem)
        db.flush()
    elif isinstance(rem_data, dict) and action in ("created", "updated"):
        if rem_data.get("title"):
            rem.title = str(rem_data["title"])
        if rem_data.get("category"):
            rem.category = str(rem_data["category"])
        if rem_data.get("due_at"):
            rem.due_at = parse_iso_utc(str(rem_data["due_at"]))
        if rem_data.get("repeat"):
            rem.repeat = str(rem_data["repeat"])
        if "repeat_interval_min" in rem_data:
            rem.repeat_interval_min = int(rem_data["repeat_interval_min"])
        if "notes" in rem_data:
            rem.notes = str(rem_data["notes"])

    apply_reminder_action(rem, action, snooze_dt, now)

    ev_row = ReminderEvent(
        event_id=event_id,
        reminder_id=rem.reminder_id,
        astronaut_id=astronaut_id,
        action=action,
        at=at_dt,
        snooze_until=snooze_dt,
        actor=f"device:{device.device_id}",
        source=env.source,
        created_at=now,
    )
    db.add(ev_row)

    ast = db.get(Astronaut, astronaut_id)
    if ast is not None:
        ast.reminder_version += 1
    db.flush()

    push_reminders_to_astronaut(db, astronaut_id)
    return event_id, False, rem


def apply_reminder_action(
    rem: Reminder,
    action: str,
    snooze_until: datetime | None,
    now: datetime,
) -> None:
    """Apply a reminder lifecycle event (fired, snoozed, completed, dismissed, cancelled)."""
    if action == "fired":
        rem.status = "due"
    elif action == "snoozed":
        rem.status = "snoozed"
        rem.snooze_until = snooze_until or (now + timedelta(minutes=10))
    elif action == "completed":
        rem.snooze_until = None
        if rem.repeat == "daily":
            next_due = rem.due_at + timedelta(days=1)
            while next_due <= now:
                next_due += timedelta(days=1)
            rem.due_at = next_due
            rem.status = "scheduled"
        elif rem.repeat == "interval" and rem.repeat_interval_min > 0:
            rem.due_at = max(rem.due_at, now) + timedelta(minutes=rem.repeat_interval_min)
            rem.status = "scheduled"
        else:
            rem.status = "completed"
    elif action == "dismissed":
        rem.status = "dismissed"
        rem.snooze_until = None
    elif action == "cancelled":
        rem.status = "cancelled"
        rem.snooze_until = None
    rem.updated_at = now


def _handle_device_assistant_mqtt(
    db: Session,
    device: Device,
    astronaut_id: str | None,
    payload: dict[str, Any],
) -> None:
    req_id = str(payload.get("request_id") or f"REQ-{device.device_id}")
    question = str(payload.get("text") or "").strip()
    want_audio = bool(payload.get("want_audio", False))
    try:
        res = ask_assistant(
            db=db,
            question=question,
            astronaut_id=astronaut_id,
            channel="device",
            speak=want_audio,
            request_id=req_id,
        )
        short_text = res["answer"][:480]
        compact_sources = [
            {"n": s["n"], "title": s["title"], "year": s.get("year")}
            for s in (res.get("sources") or [])[:3]
        ]
        down_payload = {
            "request_id": req_id,
            "text": short_text,
            "intent": res["intent"],
            "sources": compact_sources,
            "audio_url": res.get("audio_url"),
            "error": None,
            "latency_ms": int(res["latency_ms"].get("total", 0)),
        }
    except Exception as exc:
        down_payload = {
            "request_id": req_id,
            "text": "",
            "intent": "error",
            "sources": [],
            "audio_url": None,
            "error": str(exc)[:200],
            "latency_ms": 0,
        }
    publish_downlink_to_device(
        db, device, "assistant", "assistant.response", down_payload, retain=False
    )


def check_offline_devices(db: Session, now: datetime | None = None) -> list[str]:
    """Mark devices silent for > DEVICE_OFFLINE_SECONDS (90 s) offline and emit communication_lost alerts."""
    settings = get_settings()
    ref_now = now or utcnow()
    cutoff = ref_now - timedelta(seconds=settings.DEVICE_OFFLINE_SECONDS)

    stale_devices = db.scalars(
        select(Device).where(
            Device.online.is_(True),
            Device.last_seen_at.is_not(None),
            Device.last_seen_at < cutoff,
        )
    ).all()

    marked_ids: list[str] = []
    ws_events: list[tuple[str, dict[str, Any], str | None, str]] = []

    for dev in stale_devices:
        dev.online = False
        dev.updated_at = ref_now
        marked_ids.append(dev.device_id)
        ws_events.append(("device.status", serialize_device(dev), dev.astronaut_id, dev.device_id))

        al = _raise_comm_lost_alert(db, dev, ref_now)
        if al is not None:
            ws_events.append(("alert", serialize_alert(al), dev.astronaut_id, dev.device_id))

    if marked_ids:
        db.commit()
        for m_type, payload, ast_id, dev_id in ws_events:
            ws_hub.broadcast_from_thread(
                msg_type=m_type,
                data=payload,
                astronaut_id=ast_id,
                device_id=dev_id,
                ts_utc=iso_utc(ref_now),
                source="server",
            )
    return marked_ids
