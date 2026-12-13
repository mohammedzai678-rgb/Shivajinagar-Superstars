"""Alerts and Emergency SOS endpoints (API_CONTRACT.md §2 — Alerts & SOS)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.deps import (
    assert_astronaut_read_access,
    get_client_ip,
    get_current_user,
    require_roles,
)
from backend.app.exceptions import AppError
from backend.app.models.entities import (
    Alert,
    Device,
    SOSEvent,
    User,
    iso_utc,
    parse_iso_utc,
    utcnow,
)
from backend.app.schemas.api import (
    AlertAckRequest,
    AlertReviewRequest,
    SOSAckRequest,
    SOSCancelRequest,
    SOSCreateRequest,
    SOSResolveRequest,
)
from backend.app.services.audit import record_audit, record_mission_log
from backend.app.services.downlink import publish_downlink_to_astronaut
from backend.app.services.serializers import serialize_alert, serialize_sos
from backend.app.services.ws_hub import ws_hub

router = APIRouter(tags=["alerts", "sos"])


# ---- Alerts -------------------------------------------------------------

@router.get("/alerts")
def list_alerts(
    astronaut_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    level: str | None = Query(default=None),
    since: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(Alert)
    if user.role == "astronaut":
        if not user.astronaut_id:
            return []
        if astronaut_id and astronaut_id != user.astronaut_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "Cannot read another astronaut's alerts.", code="forbidden")
        stmt = stmt.where(Alert.astronaut_id == user.astronaut_id)
    elif astronaut_id:
        stmt = stmt.where(Alert.astronaut_id == astronaut_id)

    if status_filter:
        stmt = stmt.where(Alert.status == status_filter)
    if level:
        stmt = stmt.where(Alert.level == level.upper())
    if since:
        stmt = stmt.where(Alert.updated_at >= parse_iso_utc(since))

    rows = db.scalars(stmt.order_by(Alert.started_at.desc()).limit(limit)).all()
    return [serialize_alert(a) for a in rows]


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge_alert(
    alert_id: str,
    body: AlertAckRequest,
    request: Request,
    operator_user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    al = db.get(Alert, alert_id)
    if al is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Alert '{alert_id}' not found.", code="alert_not_found")

    now = utcnow()
    if al.status == "open":
        al.status = "acknowledged"
    al.acknowledged_by = operator_user.username
    al.acknowledged_at = now
    al.ack_note = body.note
    al.updated_at = now

    record_audit(
        db,
        actor=operator_user.username,
        actor_role=operator_user.role,
        action="alert_acknowledged",
        target_type="alert",
        target_id=alert_id,
        ip_address=get_client_ip(request),
        details={"note": body.note},
    )
    db.commit()

    out = serialize_alert(al)
    ws_hub.broadcast_from_thread(
        msg_type="alert",
        data=out,
        astronaut_id=al.astronaut_id,
        device_id=al.device_id,
        source="server",
    )
    return out


@router.post("/alerts/{alert_id}/review")
def review_alert(
    alert_id: str,
    body: AlertReviewRequest,
    request: Request,
    reviewer: User = Depends(require_roles("medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    al = db.get(Alert, alert_id)
    if al is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Alert '{alert_id}' not found.", code="alert_not_found")

    now = utcnow()
    al.review_classification = body.classification
    al.reviewed_by = reviewer.username
    al.reviewed_at = now
    al.review_note = body.note
    al.updated_at = now

    record_audit(
        db,
        actor=reviewer.username,
        actor_role=reviewer.role,
        action="alert_reviewed",
        target_type="alert",
        target_id=alert_id,
        ip_address=get_client_ip(request),
        details={"classification": body.classification, "note": body.note},
    )
    db.commit()

    out = serialize_alert(al)
    ws_hub.broadcast_from_thread(
        msg_type="alert",
        data=out,
        astronaut_id=al.astronaut_id,
        device_id=al.device_id,
        source="server",
    )
    return out


# ---- Emergency SOS ------------------------------------------------------

@router.get("/sos")
def list_sos(
    status_filter: str | None = Query(default=None, alias="status"),
    astronaut_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    stmt = select(SOSEvent)
    if user.role == "astronaut":
        if not user.astronaut_id:
            return []
        if astronaut_id and astronaut_id != user.astronaut_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "Cannot read another astronaut's SOS events.", code="forbidden")
        stmt = stmt.where(SOSEvent.astronaut_id == user.astronaut_id)
    elif astronaut_id:
        stmt = stmt.where(SOSEvent.astronaut_id == astronaut_id)

    if status_filter:
        stmt = stmt.where(SOSEvent.status == status_filter)

    rows = db.scalars(stmt.order_by(SOSEvent.triggered_at.desc())).all()
    return [serialize_sos(s) for s in rows]


@router.get("/sos/{event_id}")
def get_sos_detail(
    event_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sos = db.get(SOSEvent, event_id)
    if sos is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"SOS '{event_id}' not found.", code="sos_not_found")
    if sos.astronaut_id:
        assert_astronaut_read_access(user, sos.astronaut_id)
    elif user.role == "astronaut":
        raise AppError(status.HTTP_403_FORBIDDEN, "Forbidden.", code="forbidden")
    return serialize_sos(sos)


@router.post("/sos")
def create_sos(
    body: SOSCreateRequest,
    request: Request,
    astronaut_user: User = Depends(require_roles("astronaut")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if not astronaut_user.astronaut_id:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "User has no linked astronaut_id.",
            code="missing_astronaut_id",
        )

    # Idempotent on event_id
    existing = db.get(SOSEvent, body.event_id)
    if existing is not None:
        if existing.astronaut_id != astronaut_user.astronaut_id:
            raise AppError(status.HTTP_409_CONFLICT, "SOS event_id collision.", code="sos_conflict")
        return serialize_sos(existing)

    now = utcnow()
    trig_dt = parse_iso_utc(body.triggered_at) if body.triggered_at else now
    dev = db.scalar(select(Device).where(Device.astronaut_id == astronaut_user.astronaut_id).limit(1))

    history = [
        {
            "status": "active",
            "by": astronaut_user.username,
            "note": f"SOS triggered via {body.trigger}",
            "at": iso_utc(trig_dt),
        },
        {
            "status": "received",
            "by": "server",
            "note": "Stored by base server",
            "at": iso_utc(now),
        },
    ]

    sos = SOSEvent(
        event_id=body.event_id,
        astronaut_id=astronaut_user.astronaut_id,
        device_id=dev.device_id if dev else None,
        session_id=body.session_id,
        status="received",
        cancel_requested=False,
        trigger=body.trigger,
        triggered_at=trig_dt,
        received_at=now,
        latest_vitals_json=body.latest_vitals,
        motion_json=body.motion,
        battery_json=body.battery,
        source="mobile",
        attempts=1,
        status_history_json=history,
        updated_at=now,
    )
    db.add(sos)

    record_audit(
        db,
        actor=astronaut_user.username,
        actor_role=astronaut_user.role,
        action="sos_triggered",
        target_type="sos",
        target_id=body.event_id,
        ip_address=get_client_ip(request),
        details={"astronaut_id": astronaut_user.astronaut_id, "trigger": body.trigger},
    )
    record_mission_log(
        db,
        category="sos",
        severity="critical",
        astronaut_id=astronaut_user.astronaut_id,
        summary=f"EMERGENCY SOS {body.event_id} triggered by {astronaut_user.username} ({body.trigger})",
        created_by=astronaut_user.username,
    )
    publish_downlink_to_astronaut(
        db,
        astronaut_user.astronaut_id,
        "sos",
        "sos.status",
        {
            "event_id": body.event_id,
            "status": "received",
            "by": "server",
            "note": "SOS received by Mission Control",
            "at": iso_utc(now),
        },
        retain=False,
    )
    db.commit()

    out = serialize_sos(sos)
    ws_hub.broadcast_from_thread(
        msg_type="sos",
        data=out,
        astronaut_id=sos.astronaut_id,
        device_id=sos.device_id,
        source="mobile",
    )
    return out


@router.post("/sos/{event_id}/acknowledge")
def acknowledge_sos(
    event_id: str,
    body: SOSAckRequest,
    request: Request,
    operator_user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sos = db.get(SOSEvent, event_id)
    if sos is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"SOS '{event_id}' not found.", code="sos_not_found")
    if sos.status == "resolved":
        raise AppError(status.HTTP_409_CONFLICT, "SOS is already resolved.", code="sos_already_resolved")

    now = utcnow()
    sos.status = "acknowledged"
    sos.acknowledged_by = operator_user.username
    sos.acknowledged_at = now
    sos.ack_note = body.note
    sos.updated_at = now

    hist = list(sos.status_history_json or [])
    hist.append(
        {
            "status": "acknowledged",
            "by": operator_user.username,
            "note": body.note or "Mission Control acknowledged SOS",
            "at": iso_utc(now),
        }
    )
    sos.status_history_json = hist

    record_audit(
        db,
        actor=operator_user.username,
        actor_role=operator_user.role,
        action="sos_acknowledged",
        target_type="sos",
        target_id=event_id,
        ip_address=get_client_ip(request),
        details={"note": body.note},
    )
    publish_downlink_to_astronaut(
        db,
        sos.astronaut_id,
        "sos",
        "sos.status",
        {
            "event_id": event_id,
            "status": "acknowledged",
            "by": operator_user.username,
            "note": body.note or "Mission Control acknowledged SOS",
            "at": iso_utc(now),
        },
        retain=False,
    )
    db.commit()

    out = serialize_sos(sos)
    ws_hub.broadcast_from_thread(
        msg_type="sos",
        data=out,
        astronaut_id=sos.astronaut_id,
        device_id=sos.device_id,
        source="server",
    )
    return out


@router.post("/sos/{event_id}/resolve")
def resolve_sos(
    event_id: str,
    body: SOSResolveRequest,
    request: Request,
    operator_user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    sos = db.get(SOSEvent, event_id)
    if sos is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"SOS '{event_id}' not found.", code="sos_not_found")

    now = utcnow()
    sos.status = "resolved"
    sos.resolved_by = operator_user.username
    sos.resolved_at = now
    sos.resolution_note = body.note
    sos.updated_at = now

    hist = list(sos.status_history_json or [])
    hist.append(
        {
            "status": "resolved",
            "by": operator_user.username,
            "note": body.note,
            "at": iso_utc(now),
        }
    )
    sos.status_history_json = hist

    record_audit(
        db,
        actor=operator_user.username,
        actor_role=operator_user.role,
        action="sos_resolved",
        target_type="sos",
        target_id=event_id,
        ip_address=get_client_ip(request),
        details={"note": body.note, "cancel_was_requested": sos.cancel_requested},
    )
    record_mission_log(
        db,
        category="sos",
        severity="info",
        astronaut_id=sos.astronaut_id,
        summary=f"SOS {event_id} resolved by {operator_user.username}: {body.note}",
        created_by=operator_user.username,
    )
    publish_downlink_to_astronaut(
        db,
        sos.astronaut_id,
        "sos",
        "sos.status",
        {
            "event_id": event_id,
            "status": "resolved",
            "by": operator_user.username,
            "note": body.note,
            "at": iso_utc(now),
        },
        retain=False,
    )
    db.commit()

    out = serialize_sos(sos)
    ws_hub.broadcast_from_thread(
        msg_type="sos",
        data=out,
        astronaut_id=sos.astronaut_id,
        device_id=sos.device_id,
        source="server",
    )
    return out


@router.post("/sos/{event_id}/cancel-request")
def cancel_request_sos(
    event_id: str,
    request: Request,
    body: SOSCancelRequest | None = None,
    astronaut_user: User = Depends(require_roles("astronaut")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Record astronaut's post-transmission cancel request. NEVER resolves the SOS."""
    sos = db.get(SOSEvent, event_id)
    if sos is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"SOS '{event_id}' not found.", code="sos_not_found")
    if sos.astronaut_id != astronaut_user.astronaut_id:
        raise AppError(status.HTTP_403_FORBIDDEN, "Cannot modify another astronaut's SOS.", code="forbidden")
    if sos.status == "resolved":
        raise AppError(status.HTTP_409_CONFLICT, "SOS is already resolved.", code="sos_already_resolved")

    now = utcnow()
    note_str = (body.note if body and body.note else "Astronaut requested cancellation; remains open pending operator resolution")
    sos.cancel_requested = True
    sos.status = "cancel_requested"
    sos.updated_at = now

    hist = list(sos.status_history_json or [])
    hist.append(
        {
            "status": "cancel_requested",
            "by": astronaut_user.username,
            "note": note_str,
            "at": iso_utc(now),
        }
    )
    sos.status_history_json = hist

    record_audit(
        db,
        actor=astronaut_user.username,
        actor_role=astronaut_user.role,
        action="sos_cancel_requested",
        target_type="sos",
        target_id=event_id,
        ip_address=get_client_ip(request),
        details={"note": note_str},
    )
    db.commit()

    out = serialize_sos(sos)
    ws_hub.broadcast_from_thread(
        msg_type="sos",
        data=out,
        astronaut_id=sos.astronaut_id,
        device_id=sos.device_id,
        source="mobile",
    )
    return out
