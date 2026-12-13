"""Users and Astronauts endpoints (API_CONTRACT.md §2 — Users & astronauts)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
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
    Astronaut,
    AuthSession,
    Device,
    PersonalBaseline,
    SOSEvent,
    SensorReading,
    User,
    utcnow,
)
from backend.app.schemas.api import (
    AstronautCreateRequest,
    AstronautPatchRequest,
    UserCreateRequest,
    UserPatchRequest,
)
from backend.app.services.audit import record_audit
from backend.app.services.auth import hash_password
from backend.app.services.downlink import push_config_to_device
from backend.app.services.serializers import (
    serialize_astronaut,
    serialize_latest_reading,
    serialize_user,
)

router = APIRouter(tags=["users", "astronauts"])


@router.get("/users")
def list_users(
    _admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    rows = db.scalars(select(User).order_by(User.id.asc())).all()
    return [serialize_user(u) for u in rows]


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreateRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    existing = db.scalar(select(User).where(User.username == body.username))
    if existing is not None:
        raise AppError(status.HTTP_409_CONFLICT, "Username already exists.", code="username_conflict")

    if body.role == "astronaut" and not body.astronaut_id:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "astronaut_id is required when creating a user with role='astronaut'.",
            code="missing_astronaut_id",
        )
    if body.astronaut_id:
        if db.get(Astronaut, body.astronaut_id) is None:
            raise AppError(
                status.HTTP_404_NOT_FOUND,
                f"Astronaut '{body.astronaut_id}' does not exist.",
                code="astronaut_not_found",
            )

    now = utcnow()
    user = User(
        username=body.username.strip(),
        password_hash=hash_password(body.password),
        full_name=body.full_name.strip(),
        role=body.role,
        astronaut_id=body.astronaut_id,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.flush()
    record_audit(
        db,
        actor=admin.username,
        actor_role=admin.role,
        action="user_created",
        target_type="user",
        target_id=str(user.id),
        ip_address=get_client_ip(request),
        details={"username": user.username, "role": user.role, "astronaut_id": user.astronaut_id},
    )
    db.commit()
    return serialize_user(user)


@router.patch("/users/{user_id}")
def patch_user(
    user_id: int,
    body: UserPatchRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = db.get(User, user_id)
    if target is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "User not found.", code="user_not_found")

    changes: dict[str, Any] = {}
    if body.full_name is not None:
        target.full_name = body.full_name.strip()
        changes["full_name"] = target.full_name
    if body.role is not None:
        target.role = body.role
        changes["role"] = target.role
    if body.astronaut_id is not None:
        if body.astronaut_id != "" and db.get(Astronaut, body.astronaut_id) is None:
            raise AppError(status.HTTP_404_NOT_FOUND, "Astronaut not found.", code="astronaut_not_found")
        target.astronaut_id = body.astronaut_id or None
        changes["astronaut_id"] = target.astronaut_id
    if body.is_active is not None:
        target.is_active = body.is_active
        changes["is_active"] = target.is_active
        if not body.is_active:
            for s in db.scalars(
                select(AuthSession).where(AuthSession.user_id == target.id, AuthSession.revoked_at.is_(None))
            ).all():
                s.revoked_at = utcnow()

    target.updated_at = utcnow()
    record_audit(
        db,
        actor=admin.username,
        actor_role=admin.role,
        action="user_updated",
        target_type="user",
        target_id=str(target.id),
        ip_address=get_client_ip(request),
        details=changes,
    )
    db.commit()
    return serialize_user(target)


def _next_astronaut_id(db: Session) -> str:
    ids = db.scalars(select(Astronaut.astronaut_id)).all()
    max_num = 0
    for aid in ids:
        if aid.startswith("AST-") and aid[4:].isdigit():
            max_num = max(max_num, int(aid[4:]))
    return f"AST-{max_num + 1:03d}"


@router.get("/astronauts")
def list_astronauts(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    if user.role == "astronaut":
        if not user.astronaut_id:
            return []
        ast = db.get(Astronaut, user.astronaut_id)
        rows = [ast] if ast else []
    else:
        rows = list(db.scalars(select(Astronaut).order_by(Astronaut.astronaut_id.asc())).all())

    result: list[dict[str, Any]] = []
    for a in rows:
        dev = db.scalar(
            select(Device)
            .where(Device.astronaut_id == a.astronaut_id)
            .order_by(Device.online.desc(), Device.last_seen_at.desc(), Device.device_id.asc())
            .limit(1)
        )
        result.append(serialize_astronaut(a, device=dev))
    return result


@router.post("/astronauts", status_code=status.HTTP_201_CREATED)
def create_astronaut(
    body: AstronautCreateRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    settings = get_settings()
    ast_id = (body.astronaut_id or "").strip().upper() or _next_astronaut_id(db)
    if not ast_id.startswith("AST-") or len(ast_id) < 7:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "astronaut_id must match format 'AST-<3+ chars>', e.g. 'AST-001'.",
            code="invalid_astronaut_id",
        )
    if db.get(Astronaut, ast_id) is not None:
        raise AppError(status.HTTP_409_CONFLICT, f"Astronaut '{ast_id}' already exists.", code="astronaut_conflict")

    now = utcnow()
    ast = Astronaut(
        astronaut_id=ast_id,
        full_name=body.full_name.strip(),
        call_sign=body.call_sign,
        date_of_birth=body.date_of_birth,
        mission=body.mission,
        tz_offset_min=body.tz_offset_min if body.tz_offset_min is not None else settings.TZ_OFFSET_MIN,
        share_ai_history=body.share_ai_history,
        created_at=now,
        updated_at=now,
    )
    db.add(ast)
    db.add(
        PersonalBaseline(
            astronaut_id=ast_id,
            status="learning",
            training_duration_s=0,
            valid_observations=0,
            confidence=0.0,
            simulated=False,
        )
    )
    record_audit(
        db,
        actor=admin.username,
        actor_role=admin.role,
        action="astronaut_created",
        target_type="astronaut",
        target_id=ast_id,
        ip_address=get_client_ip(request),
        details={"full_name": ast.full_name},
    )
    db.commit()
    return serialize_astronaut(ast, device=None)


@router.get("/astronauts/{astronaut_id}")
def get_astronaut(
    astronaut_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    assert_astronaut_read_access(user, astronaut_id)
    ast = db.get(Astronaut, astronaut_id)
    if ast is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    dev = db.scalar(
        select(Device)
        .where(Device.astronaut_id == astronaut_id)
        .order_by(Device.online.desc(), Device.last_seen_at.desc(), Device.device_id.asc())
        .limit(1)
    )
    latest = db.scalar(
        select(SensorReading)
        .where(SensorReading.astronaut_id == astronaut_id)
        .order_by(SensorReading.ts_utc.desc())
        .limit(1)
    )
    pb = db.get(PersonalBaseline, astronaut_id)
    open_alerts = db.scalar(
        select(func.count()).select_from(Alert).where(
            Alert.astronaut_id == astronaut_id,
            Alert.status.in_(("open", "acknowledged")),
        )
    ) or 0
    active_sos = db.scalar(
        select(func.count()).select_from(SOSEvent).where(
            SOSEvent.astronaut_id == astronaut_id,
            SOSEvent.status != "resolved",
        )
    ) or 0

    out = serialize_astronaut(ast, device=dev)
    out["current_status"] = {
        "latest_vitals": serialize_latest_reading(latest) if latest else None,
        "overall": latest.overall if latest else "UNRELIABLE",
        "baseline_status": pb.status if pb else "learning",
        "open_alerts": int(open_alerts),
        "active_sos": int(active_sos),
    }
    return out


@router.patch("/astronauts/{astronaut_id}")
def patch_astronaut(
    astronaut_id: str,
    body: AstronautPatchRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ast = db.get(Astronaut, astronaut_id)
    if ast is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    if user.role == "astronaut":
        if user.astronaut_id != astronaut_id:
            raise AppError(status.HTTP_403_FORBIDDEN, "Cannot modify another astronaut.", code="forbidden")
        non_privacy_fields = [
            body.full_name,
            body.call_sign,
            body.date_of_birth,
            body.mission,
            body.tz_offset_min,
            body.safety_net,
        ]
        if any(f is not None for f in non_privacy_fields):
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Astronaut users may only update share_ai_history.",
                code="forbidden_field",
            )
        if body.share_ai_history is not None:
            ast.share_ai_history = body.share_ai_history
    elif user.role == "admin":
        if body.full_name is not None:
            ast.full_name = body.full_name.strip()
        if body.call_sign is not None:
            ast.call_sign = body.call_sign
        if body.date_of_birth is not None:
            ast.date_of_birth = body.date_of_birth
        if body.mission is not None:
            ast.mission = body.mission
        if body.tz_offset_min is not None:
            ast.tz_offset_min = body.tz_offset_min
        if body.share_ai_history is not None:
            ast.share_ai_history = body.share_ai_history
        if body.safety_net is not None:
            ast.safety_net_json = body.safety_net
    else:
        raise AppError(status.HTTP_403_FORBIDDEN, "Only admin may modify astronaut profiles.", code="forbidden_role")

    ast.updated_at = utcnow()
    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="astronaut_updated",
        target_type="astronaut",
        target_id=astronaut_id,
        ip_address=get_client_ip(request),
        details=body.model_dump(exclude_none=True),
    )

    dev = db.scalar(
        select(Device)
        .where(Device.astronaut_id == astronaut_id)
        .order_by(Device.online.desc(), Device.last_seen_at.desc(), Device.device_id.asc())
        .limit(1)
    )
    if dev is not None and user.role == "admin":
        push_config_to_device(db, dev)

    db.commit()
    return serialize_astronaut(ast, device=dev)
