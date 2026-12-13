"""Security audit log and operational mission log helpers."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.app.models.entities import AuditLog, MissionLog, utcnow


def record_audit(
    db: Session,
    actor: str,
    action: str,
    actor_role: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    entry = AuditLog(
        actor=actor,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        ip_address=ip_address,
        details_json=details,
        created_at=utcnow(),
    )
    db.add(entry)
    return entry


def record_mission_log(
    db: Session,
    category: str,
    summary: str,
    astronaut_id: str | None = None,
    severity: str = "info",
    details: dict[str, Any] | None = None,
    created_by: str = "system",
) -> MissionLog:
    entry = MissionLog(
        astronaut_id=astronaut_id,
        category=category,
        severity=severity,
        summary=summary,
        details_json=details,
        created_by=created_by,
        created_at=utcnow(),
    )
    db.add(entry)
    return entry
