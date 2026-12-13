"""Assigned exercise plans and their protected image files."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.database.session import get_db
from backend.app.deps import assert_astronaut_read_access, get_client_ip, get_current_user, require_roles
from backend.app.exceptions import AppError
from backend.app.models.entities import Astronaut, ExercisePlan, User, iso_utc, utcnow
from backend.app.services.audit import record_audit

router = APIRouter(prefix="/exercises", tags=["exercises"])
MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_TYPES = {
    "image/jpeg": ("jpg", lambda b: b.startswith(b"\xff\xd8\xff")),
    "image/png": ("png", lambda b: b.startswith(b"\x89PNG\r\n\x1a\n")),
    "image/webp": ("webp", lambda b: len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP"),
}


def _image_dir() -> Path:
    path = Path(get_settings().HW2_DATA_DIR).expanduser().resolve() / "exercise-images"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _serialize(plan: ExercisePlan) -> dict[str, Any]:
    return {
        "exercise_id": plan.exercise_id,
        "astronaut_id": plan.astronaut_id,
        "title": plan.title,
        "instructions": plan.instructions,
        "image_url": f"/exercises/{plan.exercise_id}/image",
        "image_mime": plan.image_mime,
        "created_by": plan.created_by,
        "created_at": iso_utc(plan.created_at),
    }


@router.get("")
def list_exercises(
    astronaut_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    scope = astronaut_id or user.astronaut_id
    if user.role == "astronaut" and not scope:
        return []
    stmt = select(ExercisePlan)
    if scope:
        assert_astronaut_read_access(user, scope)
        stmt = stmt.where(ExercisePlan.astronaut_id == scope)
    elif user.role not in ("operator", "medical_officer", "admin"):
        raise AppError(status.HTTP_403_FORBIDDEN, "Insufficient permissions.", code="forbidden")
    rows = db.scalars(stmt.order_by(ExercisePlan.created_at.desc())).all()
    return [_serialize(row) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_exercise(
    request: Request,
    astronaut_id: str = Form(...),
    title: str = Form(...),
    instructions: str = Form(""),
    image: UploadFile = File(...),
    user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    astronaut_id = astronaut_id.strip()
    title = title.strip()
    instructions = instructions.strip()
    if not astronaut_id or not title or len(title) > 120 or len(instructions) > 2000:
        raise AppError(status.HTTP_422_UNPROCESSABLE_ENTITY, "Enter a title up to 120 characters and instructions up to 2,000 characters.", code="invalid_exercise")
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "Astronaut not found.", code="astronaut_not_found")

    mime = (image.content_type or "").lower().split(";", 1)[0].strip()
    if mime == "image/jpg":
        mime = "image/jpeg"
    image_type = IMAGE_TYPES.get(mime)
    if image_type is None:
        raise AppError(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Use a PNG, JPEG, or WebP exercise image.", code="unsupported_image")
    payload = await image.read(MAX_IMAGE_BYTES + 1)
    await image.close()
    if not payload or len(payload) > MAX_IMAGE_BYTES:
        raise AppError(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Exercise images must be 8 MB or smaller.", code="image_too_large")
    if not image_type[1](payload):
        raise AppError(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "The uploaded image content does not match its file type.", code="invalid_image")

    exercise_id = str(uuid.uuid4())
    filename = f"{uuid.uuid4().hex}.{image_type[0]}"
    image_path = _image_dir() / filename
    image_path.write_bytes(payload)
    plan = ExercisePlan(
        exercise_id=exercise_id,
        astronaut_id=astronaut_id,
        title=title,
        instructions=instructions,
        image_filename=filename,
        image_mime=mime,
        created_by=user.username,
        created_at=utcnow(),
    )
    try:
        db.add(plan)
        record_audit(
            db,
            actor=user.username,
            actor_role=user.role,
            action="exercise_plan_created",
            target_type="exercise_plan",
            target_id=exercise_id,
            ip_address=get_client_ip(request),
            details={"astronaut_id": astronaut_id, "title": title},
        )
        db.commit()
        db.refresh(plan)
    except Exception:
        db.rollback()
        image_path.unlink(missing_ok=True)
        raise
    return _serialize(plan)


@router.get("/{exercise_id}/image")
def get_exercise_image(
    exercise_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    plan = db.get(ExercisePlan, exercise_id)
    if plan is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "Exercise plan not found.", code="exercise_not_found")
    assert_astronaut_read_access(user, plan.astronaut_id)
    path = _image_dir() / plan.image_filename
    if not path.is_file():
        raise AppError(status.HTTP_404_NOT_FOUND, "Exercise image is unavailable.", code="exercise_image_missing")
    return FileResponse(
        path,
        media_type=plan.image_mime,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/{exercise_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exercise(
    exercise_id: str,
    request: Request,
    user: User = Depends(require_roles("operator", "medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> None:
    plan = db.get(ExercisePlan, exercise_id)
    if plan is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "Exercise plan not found.", code="exercise_not_found")
    image_path = _image_dir() / plan.image_filename
    db.delete(plan)
    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="exercise_plan_deleted",
        target_type="exercise_plan",
        target_id=exercise_id,
        ip_address=get_client_ip(request),
        details={"astronaut_id": plan.astronaut_id, "title": plan.title},
    )
    db.commit()
    image_path.unlink(missing_ok=True)
