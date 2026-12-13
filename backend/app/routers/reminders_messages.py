"""Reminders & Crew Messages endpoints (API_CONTRACT.md §2 — Reminders & Crew messages)."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.deps import (
    assert_astronaut_read_access,
    assert_reminder_write_access,
    get_client_ip,
    get_current_user,
    require_roles,
)
from backend.app.exceptions import AppError
from backend.app.models.entities import (
    Astronaut,
    CrewMessage,
    Reminder,
    ReminderEvent,
    User,
    iso_utc,
    parse_iso_utc,
    utcnow,
)
from backend.app.schemas.api import (
    CrewMessageCreateRequest,
    ReminderCreateRequest,
    ReminderEventCreateRequest,
    ReminderPatchRequest,
)
from backend.app.services.audit import record_audit
from backend.app.services.downlink import (
    publish_downlink_to_astronaut,
    push_reminders_to_astronaut,
)
from backend.app.services.ingestion import apply_reminder_action
from backend.app.services.serializers import (
    serialize_crew_message,
    serialize_reminder,
    serialize_reminder_event,
)
from backend.app.services.ws_hub import ws_hub

router = APIRouter(tags=["reminders", "messages"])


@router.get("/reminders")
def list_reminders(
    astronaut_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(Reminder)
    if user.role == "astronaut":
        if not user.astronaut_id:
            return []
        if astronaut_id and astronaut_id != user.astronaut_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "Cannot read another astronaut's reminders.", code="forbidden")
        stmt = stmt.where(Reminder.astronaut_id == user.astronaut_id)
    elif astronaut_id:
        stmt = stmt.where(Reminder.astronaut_id == astronaut_id)

    if status_filter:
        stmt = stmt.where(Reminder.status == status_filter)

    rows = db.scalars(stmt.order_by(Reminder.due_at.asc())).all()
    return [serialize_reminder(r) for r in rows]


@router.post("/reminders")
def create_reminder(
    body: ReminderCreateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    assert_reminder_write_access(user, body.astronaut_id)
    ast = db.get(Astronaut, body.astronaut_id)
    if ast is None:
        raise AppError(
            status.HTTP_404_NOT_FOUND,
            f"Astronaut '{body.astronaut_id}' not found.",
            code="astronaut_not_found",
        )

    rem_id = (body.reminder_id or "").strip() or str(uuid.uuid4())
    existing = db.get(Reminder, rem_id)
    if existing is not None:
        if existing.astronaut_id != body.astronaut_id:
            raise AppError(status.HTTP_409_CONFLICT, "reminder_id belongs to another astronaut.", code="reminder_conflict")
        return serialize_reminder(existing)

    now = utcnow()
    due_dt = parse_iso_utc(body.due_at)
    rem = Reminder(
        reminder_id=rem_id,
        astronaut_id=body.astronaut_id,
        title=body.title.strip(),
        category=body.category,
        due_at=due_dt,
        status="scheduled",
        repeat=body.repeat,
        repeat_interval_min=body.repeat_interval_min,
        notes=body.notes,
        created_by=user.username,
        created_at=now,
        updated_at=now,
    )
    db.add(rem)
    db.flush()

    ev = ReminderEvent(
        event_id=str(uuid.uuid4()),
        reminder_id=rem.reminder_id,
        astronaut_id=body.astronaut_id,
        action="created",
        at=now,
        actor=user.username,
        source="server",
        created_at=now,
    )
    db.add(ev)
    ast.reminder_version += 1

    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="reminder_created",
        target_type="reminder",
        target_id=rem.reminder_id,
        ip_address=get_client_ip(request),
        details={"astronaut_id": body.astronaut_id, "title": rem.title},
    )
    push_reminders_to_astronaut(db, body.astronaut_id)
    db.commit()

    out = serialize_reminder(rem)
    ws_hub.broadcast_from_thread(
        msg_type="reminder",
        data=out,
        astronaut_id=rem.astronaut_id,
        source="server",
    )
    return out


@router.patch("/reminders/{reminder_id}")
def patch_reminder(
    reminder_id: str,
    body: ReminderPatchRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rem = db.get(Reminder, reminder_id)
    if rem is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Reminder '{reminder_id}' not found.", code="reminder_not_found")
    assert_reminder_write_access(user, rem.astronaut_id)

    next_repeat = body.repeat if body.repeat is not None else rem.repeat
    next_interval = (
        body.repeat_interval_min if body.repeat_interval_min is not None else rem.repeat_interval_min
    )
    if next_repeat == "interval" and next_interval < 1:
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "repeat_interval_min must be at least 1 for interval reminders.",
            code="invalid_reminder_repeat",
        )

    now = utcnow()
    if body.title is not None:
        rem.title = body.title.strip()
    if body.category is not None:
        rem.category = body.category
    if body.due_at is not None:
        rem.due_at = parse_iso_utc(body.due_at)
    if body.status is not None:
        rem.status = body.status
    if body.repeat is not None:
        rem.repeat = body.repeat
    if body.repeat_interval_min is not None:
        rem.repeat_interval_min = body.repeat_interval_min
    if body.snooze_until is not None:
        rem.snooze_until = parse_iso_utc(body.snooze_until) if body.snooze_until else None
    if body.notes is not None:
        rem.notes = body.notes
    rem.updated_at = now

    ev = ReminderEvent(
        event_id=str(uuid.uuid4()),
        reminder_id=rem.reminder_id,
        astronaut_id=rem.astronaut_id,
        action="updated",
        at=now,
        snooze_until=rem.snooze_until,
        actor=user.username,
        source="server",
        created_at=now,
    )
    db.add(ev)
    ast = db.get(Astronaut, rem.astronaut_id)
    if ast is not None:
        ast.reminder_version += 1

    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="reminder_updated",
        target_type="reminder",
        target_id=rem.reminder_id,
        ip_address=get_client_ip(request),
        details=body.model_dump(exclude_none=True),
    )
    push_reminders_to_astronaut(db, rem.astronaut_id)
    db.commit()

    out = serialize_reminder(rem)
    ws_hub.broadcast_from_thread(
        msg_type="reminder",
        data=out,
        astronaut_id=rem.astronaut_id,
        source="server",
    )
    return out


@router.post("/reminders/{reminder_id}/events")
def create_reminder_event(
    reminder_id: str,
    body: ReminderEventCreateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rem = db.get(Reminder, reminder_id)
    if rem is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Reminder '{reminder_id}' not found.", code="reminder_not_found")
    assert_reminder_write_access(user, rem.astronaut_id)

    # Idempotent on event_id
    existing_ev = db.get(ReminderEvent, body.event_id)
    if existing_ev is not None:
        return {
            "event": serialize_reminder_event(existing_ev),
            "reminder": serialize_reminder(rem),
            "duplicate": True,
        }

    now = utcnow()
    at_dt = parse_iso_utc(body.at) if body.at else now
    snooze_dt = parse_iso_utc(body.snooze_until) if body.snooze_until else None

    apply_reminder_action(rem, body.action, snooze_dt, now)

    ev = ReminderEvent(
        event_id=body.event_id,
        reminder_id=rem.reminder_id,
        astronaut_id=rem.astronaut_id,
        action=body.action,
        at=at_dt,
        snooze_until=rem.snooze_until,
        actor=user.username,
        source="server",
        created_at=now,
    )
    db.add(ev)
    ast = db.get(Astronaut, rem.astronaut_id)
    if ast is not None:
        ast.reminder_version += 1

    push_reminders_to_astronaut(db, rem.astronaut_id)
    db.commit()

    out_rem = serialize_reminder(rem)
    ws_hub.broadcast_from_thread(
        msg_type="reminder",
        data=out_rem,
        astronaut_id=rem.astronaut_id,
        source="server",
    )
    return {
        "event": serialize_reminder_event(ev),
        "reminder": out_rem,
        "duplicate": False,
    }


@router.get("/reminders/{reminder_id}/events")
def list_reminder_events(
    reminder_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rem = db.get(Reminder, reminder_id)
    if rem is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Reminder '{reminder_id}' not found.", code="reminder_not_found")
    assert_astronaut_read_access(user, rem.astronaut_id)

    rows = db.scalars(
        select(ReminderEvent)
        .where(ReminderEvent.reminder_id == reminder_id)
        .order_by(ReminderEvent.at.asc())
    ).all()
    return [serialize_reminder_event(ev) for ev in rows]


# ---- Crew messages ------------------------------------------------------

@router.post("/astronauts/{astronaut_id}/messages", status_code=status.HTTP_201_CREATED)
def send_crew_message(
    astronaut_id: str,
    body: CrewMessageCreateRequest,
    request: Request,
    sender_user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    now = utcnow()
    msg_id = str(uuid.uuid4())
    sender_label = f"Mission Control ({sender_user.username})"
    wire_payload = {
        "message_id": msg_id,
        "from": sender_label,
        "text": body.text.strip(),
        "at": iso_utc(now),
        "priority": body.priority,
    }
    msg = CrewMessage(
        message_id=msg_id,
        astronaut_id=astronaut_id,
        sender=sender_label,
        sender_user_id=sender_user.id,
        text=body.text.strip(),
        priority=body.priority,
        delivered_mqtt=False,
        created_at=now,
    )
    db.add(msg)
    record_audit(
        db,
        actor=sender_user.username,
        actor_role=sender_user.role,
        action="crew_message_sent",
        target_type="astronaut",
        target_id=astronaut_id,
        ip_address=get_client_ip(request),
        details={"message_id": msg_id, "priority": body.priority},
    )
    db.commit()

    # Persist before publishing so an immediate wearable receipt can resolve this row.
    publish_downlink_to_astronaut(
        db, astronaut_id, "message", "crew.message", wire_payload, retain=False
    )
    db.commit()

    out = serialize_crew_message(msg)
    ws_hub.broadcast_from_thread(
        msg_type="message",
        data=out,
        astronaut_id=astronaut_id,
        source="server",
    )
    return out


@router.post("/astronauts/{astronaut_id}/messages/upload", status_code=status.HTTP_201_CREATED)
async def upload_crew_message_file(
    astronaut_id: str,
    request: Request,
    file: UploadFile = File(...),
    priority: str = Form("normal"),
    note: str = Form(""),
    sender_user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")
    if priority not in ("normal", "urgent"):
        raise AppError(status.HTTP_400_BAD_REQUEST, "priority must be 'normal' or 'urgent'.", code="invalid_priority")

    raw_bytes = await file.read(65537)
    if not raw_bytes:
        raise AppError(status.HTTP_400_BAD_REQUEST, "Uploaded message file is empty.", code="empty_message_file")
    if len(raw_bytes) > 65536:
        raise AppError(status.HTTP_400_BAD_REQUEST, "Message file must be <= 64 KB.", code="file_too_large")

    try:
        file_text = raw_bytes.decode("utf-8-sig").strip()
    except UnicodeDecodeError as exc:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "Message file must be UTF-8 text (.txt, .md, .csv, .json, .log).",
            code="invalid_message_encoding",
        ) from exc

    prefix = note.strip()
    combined = f"{prefix}\n{file_text}".strip() if prefix else file_text
    if not combined:
        raise AppError(status.HTTP_400_BAD_REQUEST, "Uploaded message content cannot be blank.", code="empty_message_file")
    combined = combined[:1800]

    now = utcnow()
    msg_id = str(uuid.uuid4())
    sender_label = f"Mission Control ({sender_user.username})"
    wire_payload = {
        "message_id": msg_id,
        "from": sender_label,
        "text": combined,
        "at": iso_utc(now),
        "priority": priority,
    }
    msg = CrewMessage(
        message_id=msg_id,
        astronaut_id=astronaut_id,
        sender=sender_label,
        sender_user_id=sender_user.id,
        text=combined,
        priority=priority,
        delivered_mqtt=False,
        created_at=now,
    )
    db.add(msg)
    record_audit(
        db,
        actor=sender_user.username,
        actor_role=sender_user.role,
        action="crew_message_uploaded",
        target_type="astronaut",
        target_id=astronaut_id,
        ip_address=get_client_ip(request),
        details={"message_id": msg_id, "filename": file.filename, "priority": priority},
    )
    db.commit()

    publish_downlink_to_astronaut(
        db, astronaut_id, "message", "crew.message", wire_payload, retain=False
    )
    db.commit()

    out = serialize_crew_message(msg)
    ws_hub.broadcast_from_thread(
        msg_type="message",
        data=out,
        astronaut_id=astronaut_id,
        source="server",
    )
    return out


@router.get("/astronauts/{astronaut_id}/messages")
def list_crew_messages(
    astronaut_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    assert_astronaut_read_access(user, astronaut_id)
    rows = db.scalars(
        select(CrewMessage)
        .where(CrewMessage.astronaut_id == astronaut_id)
        .order_by(CrewMessage.created_at.desc())
        .limit(limit)
    ).all()
    return [serialize_crew_message(m) for m in rows]
