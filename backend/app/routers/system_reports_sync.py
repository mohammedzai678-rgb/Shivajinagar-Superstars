"""Dashboard overview, offline sync, CSV/PDF reports, audit logs, and health endpoints.

Conforms strictly to protocol/API_CONTRACT.md §2 (Dashboard, sync, reports, audit, health).
"""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import Response, StreamingResponse
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.baseline.engine import get_baseline_summary
from backend.app.config import get_settings
from backend.app.database.session import check_db_health, get_db
from backend.app.deps import (
    assert_astronaut_read_access,
    assert_reminder_write_access,
    get_client_ip,
    get_current_user,
    require_roles,
)
from backend.app.exceptions import AppError
from backend.app.models.entities import (
    Alert,
    Astronaut,
    AuditLog,
    CrewMessage,
    Device,
    PersonalBaseline,
    Reminder,
    ReminderEvent,
    SOSEvent,
    SensorReading,
    User,
    iso_utc,
    parse_iso_utc,
    utcnow,
)
from backend.app.schemas.api import SyncPushRequest
from backend.app.services.assistant_service import check_ai_health
from backend.app.services.audit import record_audit, record_mission_log
from backend.app.services.downlink import publish_downlink_to_astronaut, push_reminders_to_astronaut
from backend.app.services.ingestion import apply_reminder_action
from backend.app.services.mqtt_gateway import mqtt_gateway
from backend.app.services.serializers import (
    contact_value_for_display,
    serialize_alert,
    serialize_astronaut,
    serialize_audit_log,
    serialize_crew_message,
    serialize_device,
    serialize_latest_reading,
    serialize_reminder,
    serialize_reminder_event,
    serialize_sos,
)
from backend.app.services.ws_hub import ws_hub

router = APIRouter(tags=["dashboard", "sync", "reports", "audit", "health"])


@router.get("/health")
def get_health() -> dict[str, Any]:
    db_state = check_db_health()
    mqtt_state = mqtt_gateway.health_status()
    ai_state = check_ai_health()
    overall = "ok" if db_state == "ok" else "degraded"
    return {
        "status": overall,
        "db": db_state,
        "mqtt": mqtt_state,
        "ollama": ai_state.get("ollama", "unavailable"),
        "vector_db": ai_state.get("vector_db", "unavailable"),
        "model": ai_state.get("model", get_settings().OLLAMA_MODEL),
        "version": "1.0.0",
    }


@router.get("/dashboard/overview")
def dashboard_overview(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Astronaut).order_by(Astronaut.astronaut_id.asc())
    if user.role == "astronaut":
        if not user.astronaut_id:
            return {
                "generated_at": iso_utc(utcnow()),
                "active_astronauts_count": 0,
                "online_devices_count": 0,
                "active_sos_count": 0,
                "open_alerts_count": 0,
                "astronauts": [],
            }
        stmt = stmt.where(Astronaut.astronaut_id == user.astronaut_id)

    astronauts = db.scalars(stmt).all()
    items: list[dict[str, Any]] = []
    online_devices_count = 0
    total_active_sos = 0
    total_open_alerts = 0

    for ast in astronauts:
        device = db.scalar(
            select(Device)
            .where(Device.astronaut_id == ast.astronaut_id)
            .order_by(Device.online.desc(), Device.last_seen_at.desc(), Device.device_id.asc())
        )
        if device and device.online:
            online_devices_count += 1

        latest_reading = db.scalar(
            select(SensorReading)
            .where(SensorReading.astronaut_id == ast.astronaut_id)
            .order_by(SensorReading.ts_utc.desc())
            .limit(1)
        )

        open_alerts = db.scalars(
            select(Alert)
            .where(Alert.astronaut_id == ast.astronaut_id, Alert.status != "resolved")
            .order_by(Alert.updated_at.desc())
        ).all()

        active_sos = db.scalars(
            select(SOSEvent)
            .where(SOSEvent.astronaut_id == ast.astronaut_id, SOSEvent.status != "resolved")
            .order_by(SOSEvent.triggered_at.desc())
        ).all()

        pending_reminders = db.scalars(
            select(Reminder)
            .where(
                Reminder.astronaut_id == ast.astronaut_id,
                Reminder.status.in_(("scheduled", "due", "snoozed")),
            )
            .order_by(Reminder.due_at.asc())
        ).all()

        pb = db.get(PersonalBaseline, ast.astronaut_id)
        baseline_info = get_baseline_summary(db, ast.astronaut_id)

        # Determine overall live status
        overall_level = "UNRELIABLE"
        if active_sos or any(a.level == "RED" for a in open_alerts):
            overall_level = "RED"
        elif any(a.level == "AMBER" for a in open_alerts):
            overall_level = "AMBER"
        elif latest_reading is not None:
            overall_level = latest_reading.overall

        total_active_sos += len(active_sos)
        total_open_alerts += len(open_alerts)

        items.append(
            {
                "astronaut": serialize_astronaut(ast, device),
                "device": serialize_device(device) if device else None,
                "device_online": bool(device.online) if device else False,
                "last_seen_at": iso_utc(device.last_seen_at) if device else (
                    iso_utc(latest_reading.ts_utc) if latest_reading else None
                ),
                "battery_pct": (
                    None if device and device.battery_valid is False else (
                        device.battery_pct
                        if device and device.battery_pct is not None
                        else (latest_reading.battery_pct if latest_reading else None)
                    )
                ),
                "latest_vitals": serialize_latest_reading(latest_reading) if latest_reading else None,
                "overall_level": overall_level,
                "open_alerts_count": len(open_alerts),
                "open_alerts": [serialize_alert(a) for a in open_alerts[:10]],
                "active_sos_count": len(active_sos),
                "active_sos": [serialize_sos(s) for s in active_sos],
                "pending_reminders_count": len(pending_reminders),
                "pending_reminders": [serialize_reminder(r) for r in pending_reminders[:10]],
                "baseline_status": pb.status if pb else "learning",
                "baseline": baseline_info,
            }
        )

    return {
        "generated_at": iso_utc(utcnow()),
        "active_astronauts_count": len(astronauts),
        "online_devices_count": online_devices_count,
        "active_sos_count": total_active_sos,
        "open_alerts_count": total_open_alerts,
        "astronauts": items,
    }


@router.get("/sync/changes")
def sync_changes(
    since: str | None = Query(default=None, description="ISO-8601 UTC watermark"),
    astronaut_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = utcnow()
    try:
        since_dt = parse_iso_utc(since) if since else datetime(1970, 1, 1, tzinfo=now.tzinfo)
    except Exception as exc:
        raise AppError(status.HTTP_400_BAD_REQUEST, f"Invalid 'since' timestamp: {since}", code="invalid_timestamp") from exc

    scope_ast: str | None = astronaut_id
    if user.role == "astronaut":
        if scope_ast and scope_ast != user.astronaut_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "Cannot sync another astronaut's records.", code="forbidden")
        scope_ast = user.astronaut_id

    rem_stmt = select(Reminder).where(Reminder.updated_at >= since_dt).order_by(Reminder.updated_at.asc())
    ev_stmt = select(ReminderEvent).where(ReminderEvent.created_at >= since_dt).order_by(ReminderEvent.created_at.asc())
    al_stmt = select(Alert).where(Alert.updated_at >= since_dt).order_by(Alert.updated_at.asc())
    sos_stmt = select(SOSEvent).where(SOSEvent.updated_at >= since_dt).order_by(SOSEvent.updated_at.asc())
    msg_stmt = select(CrewMessage).where(CrewMessage.created_at >= since_dt).order_by(CrewMessage.created_at.asc())

    if scope_ast:
        rem_stmt = rem_stmt.where(Reminder.astronaut_id == scope_ast)
        ev_stmt = ev_stmt.where(ReminderEvent.astronaut_id == scope_ast)
        al_stmt = al_stmt.where(Alert.astronaut_id == scope_ast)
        sos_stmt = sos_stmt.where(SOSEvent.astronaut_id == scope_ast)
        msg_stmt = msg_stmt.where(CrewMessage.astronaut_id == scope_ast)

    return {
        "server_time": iso_utc(now),
        "reminders": [serialize_reminder(r) for r in db.scalars(rem_stmt).all()],
        "reminder_events": [serialize_reminder_event(e) for e in db.scalars(ev_stmt).all()],
        "alerts": [serialize_alert(a) for a in db.scalars(al_stmt).all()],
        "sos_events": [serialize_sos(s) for s in db.scalars(sos_stmt).all()],
        "messages": [serialize_crew_message(m) for m in db.scalars(msg_stmt).all()],
    }


@router.post("/sync/push")
def sync_push(
    body: SyncPushRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    now = utcnow()
    accepted: list[str] = []
    duplicates: list[str] = []
    rejected: list[dict[str, str]] = []
    touched_astronauts: set[str] = set()
    ws_queue: list[tuple[str, dict[str, Any], str | None]] = []

    # 1. Reminders (last-writer-wins on updated_at, idempotent on reminder_id)
    for item in body.reminders:
        rem_id = str(item.get("reminder_id") or uuid.uuid4())
        target_ast = str(item.get("astronaut_id") or user.astronaut_id or "").strip()
        if not target_ast:
            rejected.append({"id": rem_id, "reason": "missing_astronaut_id"})
            continue
        try:
            assert_reminder_write_access(user, target_ast)
        except AppError as exc:
            rejected.append({"id": rem_id, "reason": exc.code})
            continue
        if db.get(Astronaut, target_ast) is None:
            rejected.append({"id": rem_id, "reason": "astronaut_not_found"})
            continue

        try:
            due_dt = parse_iso_utc(str(item["due_at"]))
            incoming_updated = parse_iso_utc(str(item["updated_at"])) if item.get("updated_at") else now
        except Exception:
            rejected.append({"id": rem_id, "reason": "invalid_timestamp"})
            continue

        existing = db.get(Reminder, rem_id)
        if existing is None:
            rem = Reminder(
                reminder_id=rem_id,
                astronaut_id=target_ast,
                title=str(item.get("title") or "Reminder"),
                category=str(item.get("category") or "custom"),
                due_at=due_dt,
                status=str(item.get("status") or "scheduled"),
                repeat=str(item.get("repeat") or "none"),
                repeat_interval_min=int(item.get("repeat_interval_min") or 0),
                snooze_until=parse_iso_utc(str(item["snooze_until"])) if item.get("snooze_until") else None,
                notes=str(item.get("notes") or ""),
                created_by=user.username,
                created_at=now,
                updated_at=incoming_updated,
            )
            db.add(rem)
            db.flush()
            accepted.append(rem_id)
            touched_astronauts.add(target_ast)
            ws_queue.append(("reminder", serialize_reminder(rem), target_ast))
        else:
            if existing.astronaut_id != target_ast:
                rejected.append({"id": rem_id, "reason": "astronaut_mismatch"})
                continue
            if incoming_updated > existing.updated_at:
                existing.title = str(item.get("title", existing.title))
                existing.category = str(item.get("category", existing.category))
                existing.due_at = due_dt
                if item.get("status"):
                    existing.status = str(item["status"])
                if item.get("repeat"):
                    existing.repeat = str(item["repeat"])
                if "repeat_interval_min" in item:
                    existing.repeat_interval_min = int(item["repeat_interval_min"])
                if "snooze_until" in item:
                    existing.snooze_until = (
                        parse_iso_utc(str(item["snooze_until"])) if item["snooze_until"] else None
                    )
                if "notes" in item:
                    existing.notes = str(item["notes"])
                existing.updated_at = incoming_updated
                db.flush()
                accepted.append(rem_id)
                touched_astronauts.add(target_ast)
                ws_queue.append(("reminder", serialize_reminder(existing), target_ast))
            else:
                duplicates.append(rem_id)

    # 2. Reminder events (idempotent on event_id)
    for ev in body.reminder_events:
        ev_id = str(ev.get("event_id") or "").strip()
        rem_id = str(ev.get("reminder_id") or "").strip()
        action = str(ev.get("action") or "").strip()
        if not ev_id or not rem_id or not action:
            rejected.append({"id": ev_id or "unknown", "reason": "missing_fields"})
            continue

        if db.get(ReminderEvent, ev_id) is not None:
            duplicates.append(ev_id)
            continue

        rem = db.get(Reminder, rem_id)
        if rem is None:
            rejected.append({"id": ev_id, "reason": "reminder_not_found"})
            continue

        try:
            assert_reminder_write_access(user, rem.astronaut_id)
        except AppError as exc:
            rejected.append({"id": ev_id, "reason": exc.code})
            continue

        try:
            at_dt = parse_iso_utc(str(ev["at"])) if ev.get("at") else now
            snooze_dt = parse_iso_utc(str(ev["snooze_until"])) if ev.get("snooze_until") else None
        except Exception:
            rejected.append({"id": ev_id, "reason": "invalid_timestamp"})
            continue

        apply_reminder_action(rem, action, snooze_dt, now)
        ev_row = ReminderEvent(
            event_id=ev_id,
            reminder_id=rem.reminder_id,
            astronaut_id=rem.astronaut_id,
            action=action,
            at=at_dt,
            snooze_until=snooze_dt,
            actor=user.username,
            source="mobile",
            created_at=now,
        )
        db.add(ev_row)
        db.flush()
        accepted.append(ev_id)
        touched_astronauts.add(rem.astronaut_id)
        ws_queue.append(("reminder", serialize_reminder(rem), rem.astronaut_id))

    # 3. SOS events (idempotent on event_id; cancel_requested never auto-resolves)
    for s_item in body.sos_events:
        ev_id = str(s_item.get("event_id") or "").strip()
        if not ev_id:
            rejected.append({"id": "unknown", "reason": "missing_event_id"})
            continue

        target_ast = str(s_item.get("astronaut_id") or user.astronaut_id or "").strip()
        if user.role == "astronaut":
            if not user.astronaut_id or (target_ast and target_ast != user.astronaut_id):
                rejected.append({"id": ev_id, "reason": "forbidden_astronaut_scope"})
                continue
            target_ast = user.astronaut_id
        elif not target_ast:
            rejected.append({"id": ev_id, "reason": "missing_astronaut_id"})
            continue

        incoming_status = str(s_item.get("status") or "active")
        existing_sos = db.get(SOSEvent, ev_id)
        if existing_sos is not None:
            if incoming_status == "cancel_requested" and not existing_sos.cancel_requested:
                existing_sos.cancel_requested = True
                if existing_sos.status != "resolved":
                    existing_sos.status = "cancel_requested"
                hist = list(existing_sos.status_history_json or [])
                hist.append(
                    {
                        "status": "cancel_requested",
                        "by": user.username,
                        "note": "Cancel requested via offline sync; stays open until operator resolves",
                        "at": iso_utc(now),
                    }
                )
                existing_sos.status_history_json = hist
                existing_sos.updated_at = now
                db.flush()
                accepted.append(ev_id)
                ws_queue.append(("sos", serialize_sos(existing_sos), existing_sos.astronaut_id))
            else:
                duplicates.append(ev_id)
            continue

        try:
            trig_dt = parse_iso_utc(str(s_item["triggered_at"])) if s_item.get("triggered_at") else now
        except Exception:
            rejected.append({"id": ev_id, "reason": "invalid_timestamp"})
            continue

        assigned_dev = db.scalar(select(Device).where(Device.astronaut_id == target_ast))
        init_status = "cancel_requested" if incoming_status == "cancel_requested" else "received"
        sos = SOSEvent(
            event_id=ev_id,
            astronaut_id=target_ast,
            device_id=assigned_dev.device_id if assigned_dev else None,
            session_id=s_item.get("session_id"),
            status=init_status,
            cancel_requested=(incoming_status == "cancel_requested"),
            trigger=str(s_item.get("trigger") or "mobile"),
            triggered_at=trig_dt,
            received_at=now,
            latest_vitals_json=s_item.get("latest_vitals"),
            motion_json=s_item.get("motion"),
            battery_json=s_item.get("battery"),
            source="mobile",
            attempts=1,
            status_history_json=[
                {"status": "active", "by": user.username, "note": "Triggered offline on mobile", "at": iso_utc(trig_dt)},
                {"status": init_status, "by": "server", "note": "Synchronized to base server", "at": iso_utc(now)},
            ],
            updated_at=now,
        )
        db.add(sos)
        record_audit(
            db,
            actor=user.username,
            actor_role=user.role,
            action="sos_synced_from_mobile",
            target_type="sos",
            target_id=ev_id,
            ip_address=get_client_ip(request),
            details={"astronaut_id": target_ast},
        )
        record_mission_log(
            db,
            category="sos",
            severity="critical",
            astronaut_id=target_ast,
            summary=f"EMERGENCY SOS {ev_id} synchronized from mobile client ({user.username})",
            created_by=user.username,
        )
        publish_downlink_to_astronaut(
            db,
            target_ast,
            "sos",
            "sos.status",
            {"event_id": ev_id, "status": init_status, "by": "server", "note": "Mobile SOS synchronized", "at": iso_utc(now)},
        )
        accepted.append(ev_id)
        ws_queue.append(("sos", serialize_sos(sos), target_ast))

    for ast_id in touched_astronauts:
        ast_obj = db.get(Astronaut, ast_id)
        if ast_obj is not None:
            ast_obj.reminder_version += 1
        push_reminders_to_astronaut(db, ast_id)

    db.commit()

    for m_type, payload, ast_id in ws_queue:
        ws_hub.broadcast_from_thread(msg_type=m_type, data=payload, astronaut_id=ast_id, source="mobile")

    return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected}


def _resolve_time_window(from_raw: str | None, to_raw: str | None) -> tuple[datetime, datetime]:
    now = utcnow()
    try:
        end_dt = parse_iso_utc(to_raw) if to_raw else now
        start_dt = parse_iso_utc(from_raw) if from_raw else (end_dt - timedelta(hours=24))
    except Exception as exc:
        raise AppError(status.HTTP_400_BAD_REQUEST, "Invalid 'from' or 'to' ISO-8601 timestamp.", code="invalid_range") from exc
    if start_dt > end_dt:
        raise AppError(status.HTTP_400_BAD_REQUEST, "'from' timestamp must not be after 'to'.", code="invalid_range")
    return start_dt, end_dt


@router.get("/reports/astronauts/{astronaut_id}/vitals.csv")
def export_vitals_csv(
    astronaut_id: str,
    from_ts: str | None = Query(default=None, alias="from"),
    to_ts: str | None = Query(default=None, alias="to"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    assert_astronaut_read_access(user, astronaut_id)
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    start_dt, end_dt = _resolve_time_window(from_ts, to_ts)
    readings = db.scalars(
        select(SensorReading)
        .where(
            SensorReading.astronaut_id == astronaut_id,
            SensorReading.ts_utc >= start_dt,
            SensorReading.ts_utc <= end_dt,
        )
        .order_by(SensorReading.ts_utc.asc())
    ).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ts_utc",
            "astronaut_id",
            "device_id",
            "session_id",
            "source",
            "time_src",
            "time_valid",
            "hr_v",
            "hr_q",
            "hr_state",
            "hr_z",
            "spo2_v",
            "spo2_q",
            "spo2_state",
            "spo2_z",
            "spo2_calibrated",
            "temp_v",
            "temp_q",
            "temp_state",
            "temp_z",
            "temp_site",
            "activity",
            "enmo_mg",
            "gyro_dps",
            "overall",
            "battery_pct",
            "rssi",
        ]
    )
    for r in readings:
        writer.writerow(
            [
                iso_utc(r.ts_utc),
                r.astronaut_id,
                r.device_id,
                r.session_id or "",
                r.source,
                r.time_src,
                r.time_valid,
                "" if r.hr_v is None else r.hr_v,
                r.hr_q,
                r.hr_state,
                "" if r.hr_z is None else round(r.hr_z, 3),
                "" if contact_value_for_display(r.spo2_v, r.spo2_q) is None else r.spo2_v,
                r.spo2_q,
                r.spo2_state,
                "" if contact_value_for_display(r.spo2_z, r.spo2_q) is None else round(r.spo2_z, 3),
                r.spo2_calibrated,
                "" if contact_value_for_display(r.temp_v, r.temp_q) is None else r.temp_v,
                r.temp_q,
                r.temp_state,
                "" if contact_value_for_display(r.temp_z, r.temp_q) is None else round(r.temp_z, 3),
                r.temp_site,
                r.activity,
                "" if r.enmo_mg is None else round(r.enmo_mg, 2),
                "" if r.gyro_dps is None else round(r.gyro_dps, 2),
                r.overall,
                "" if r.battery_pct is None else r.battery_pct,
                "" if r.rssi is None else r.rssi,
            ]
        )

    filename = f"hw2_vitals_{astronaut_id}_{start_dt.strftime('%Y%m%dT%H%MZ')}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/reports/astronauts/{astronaut_id}/summary.pdf")
def export_summary_pdf(
    astronaut_id: str,
    from_ts: str | None = Query(default=None, alias="from"),
    to_ts: str | None = Query(default=None, alias="to"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    assert_astronaut_read_access(user, astronaut_id)
    ast = db.get(Astronaut, astronaut_id)
    if ast is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    start_dt, end_dt = _resolve_time_window(from_ts, to_ts)
    readings = db.scalars(
        select(SensorReading)
        .where(
            SensorReading.astronaut_id == astronaut_id,
            SensorReading.ts_utc >= start_dt,
            SensorReading.ts_utc <= end_dt,
        )
        .order_by(SensorReading.ts_utc.asc())
    ).all()
    alerts = db.scalars(
        select(Alert)
        .where(Alert.astronaut_id == astronaut_id, Alert.started_at >= start_dt, Alert.started_at <= end_dt)
        .order_by(Alert.started_at.desc())
    ).all()
    sos_rows = db.scalars(
        select(SOSEvent)
        .where(SOSEvent.astronaut_id == astronaut_id, SOSEvent.triggered_at >= start_dt, SOSEvent.triggered_at <= end_dt)
        .order_by(SOSEvent.triggered_at.desc())
    ).all()
    baseline = get_baseline_summary(db, astronaut_id)

    n_total = len(readings)
    has_sim = any(r.source == "simulator" for r in readings)

    def _metric_row(label: str, unit: str, vals: list[float]) -> list[str]:
        if not vals:
            return [label, f"0 / {n_total}", "--", "--", "--"]
        mean_v = sum(vals) / len(vals)
        return [
            f"{label} ({unit})",
            f"{len(vals)} / {n_total} ({round(100.0 * len(vals) / max(1, n_total), 1)}% GOOD)",
            f"{min(vals):.2f}",
            f"{mean_v:.2f}",
            f"{max(vals):.2f}",
        ]

    hr_good = [r.hr_v for r in readings if r.hr_q == "GOOD" and r.hr_v is not None]
    spo2_good = [r.spo2_v for r in readings if r.spo2_q == "GOOD" and r.spo2_v is not None]
    temp_good = [r.temp_v for r in readings if r.temp_q == "GOOD" and r.temp_v is not None]

    pdf_buf = io.BytesIO()
    doc = SimpleDocTemplate(pdf_buf, pagesize=A4, title=f"HW-2 Health Summary — {astronaut_id}")
    styles = getSampleStyleSheet()
    story: list[Any] = []

    story.append(Paragraph("HW-2 — Astronaut Vitals Wearable: Mission Telemetry Summary", styles["Title"]))
    story.append(
        Paragraph(
            f"<b>Astronaut:</b> {ast.full_name} ({ast.astronaut_id}) &nbsp;|&nbsp; "
            f"<b>Mission:</b> {ast.mission or 'N/A'}<br/>"
            f"<b>Window (UTC):</b> {iso_utc(start_dt)} to {iso_utc(end_dt)}<br/>"
            f"<b>Data Provenance:</b> {'INCLUDES SIMULATED TELEMETRY' if has_sim else 'Device / Recorded Telemetry'}",
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 12))

    story.append(Paragraph("1. Quality-Filtered Physiological Summary (GOOD Readings Only)", styles["Heading2"]))
    stats_table = Table(
        [
            ["Metric", "Valid GOOD / Total", "Min", "Mean", "Max"],
            _metric_row("Heart Rate", "bpm", hr_good),
            _metric_row("SpO2 (uncalibrated)", "%", spo2_good),
            _metric_row("Wrist Skin Temp (not core)", "degC", temp_good),
        ],
        hAlign="LEFT",
    )
    stats_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0B192C")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(stats_table)
    story.append(Spacer(1, 12))

    story.append(Paragraph("2. Personal Baseline Status", styles["Heading2"]))
    story.append(
        Paragraph(
            f"Status: <b>{baseline['status']}</b> &nbsp;|&nbsp; "
            f"Approved Version: <b>{baseline['version'] or 'None'}</b> &nbsp;|&nbsp; "
            f"Confidence: <b>{baseline['confidence']:.2f}</b> &nbsp;|&nbsp; "
            f"Valid Epochs: <b>{baseline['valid_observations']}</b>",
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 12))

    story.append(Paragraph(f"3. Tiered Alerts in Window ({len(alerts)})", styles["Heading2"]))
    if alerts:
        al_rows = [["Started (UTC)", "Level", "Metric", "Rule", "Status", "Reason"]]
        for a in alerts[:20]:
            al_rows.append(
                [
                    (iso_utc(a.started_at) or "")[:19],
                    a.level,
                    a.metric,
                    a.rule,
                    a.status,
                    (a.reason or "")[:55],
                ]
            )
        t_al = Table(al_rows, hAlign="LEFT")
        t_al.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 8)]))
        story.append(t_al)
    else:
        story.append(Paragraph("No alert episodes recorded in the selected window.", styles["Normal"]))
    story.append(Spacer(1, 12))

    story.append(Paragraph(f"4. Emergency SOS Events ({len(sos_rows)})", styles["Heading2"]))
    if sos_rows:
        s_rows = [["Event ID", "Triggered (UTC)", "Trigger", "Status", "Resolved By"]]
        for s in sos_rows[:15]:
            s_rows.append(
                [
                    s.event_id,
                    (iso_utc(s.triggered_at) or "")[:19],
                    s.trigger,
                    s.status,
                    s.resolved_by or "--",
                ]
            )
        t_sos = Table(s_rows, hAlign="LEFT")
        t_sos.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey), ("FONTSIZE", (0, 0), (-1, -1), 8)]))
        story.append(t_sos)
    else:
        story.append(Paragraph("No SOS events triggered in the selected window.", styles["Normal"]))
    story.append(Spacer(1, 16))

    story.append(
        Paragraph(
            "<i>Disclaimer: HW-2 is an aerospace engineering and biomedical research prototype — NOT a certified "
            "clinical medical device. Unreliable sensor periods are excluded from averages above and accounted for "
            "in the GOOD/Total column.MAX30205 measures wrist skin temperature, not core body temperature.</i>",
            styles["Normal"],
        )
    )

    doc.build(story)
    filename = f"hw2_summary_{astronaut_id}_{start_dt.strftime('%Y%m%dT%H%MZ')}.pdf"
    return Response(
        content=pdf_buf.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/audit-logs")
def list_audit_logs(
    limit: int = Query(default=100, ge=1, le=1000),
    actor: str | None = Query(default=None),
    action: str | None = Query(default=None),
    _admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
    if actor:
        stmt = stmt.where(AuditLog.actor == actor)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    return [serialize_audit_log(row) for row in db.scalars(stmt).all()]
