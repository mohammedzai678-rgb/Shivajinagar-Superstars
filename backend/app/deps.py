"""FastAPI authentication and RBAC dependencies enforcing API_CONTRACT.md §1."""
from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Header, Request, status
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.exceptions import AppError
from backend.app.models.entities import Astronaut, Device, User
from backend.app.services.auth import decode_access_token, verify_device_credentials


def get_client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise AppError(
            status.HTTP_401_UNAUTHORIZED,
            "Missing or invalid Bearer Authorization header.",
            code="missing_bearer_token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization[len("Bearer "):].strip()
    payload = decode_access_token(token)
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Invalid token subject.", code="invalid_token") from exc

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "User account is inactive or missing.", code="unauthorized")
    return user


def require_roles(*allowed_roles: str) -> Callable[[User], User]:
    def _dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                f"Role '{user.role}' is not permitted for this operation.",
                code="forbidden_role",
            )
        return user

    return _dep


def assert_astronaut_read_access(user: User, astronaut_id: str) -> None:
    """Astronauts may read only their own astronaut_id; operator/medical_officer/admin may read all."""
    if user.role == "astronaut":
        if user.astronaut_id != astronaut_id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Astronaut users can only access their own records.",
                code="forbidden_astronaut_scope",
            )
        return
    if user.role in ("operator", "medical_officer", "admin"):
        return
    raise AppError(status.HTTP_403_FORBIDDEN, "Insufficient permissions.", code="forbidden")


def assert_reminder_write_access(user: User, astronaut_id: str) -> None:
    """Astronauts may manage only their own reminders; operator/medical_officer/admin may manage any."""
    if user.role == "astronaut":
        if user.astronaut_id != astronaut_id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Astronaut users can only manage their own reminders.",
                code="forbidden_astronaut_scope",
            )
        return
    if user.role in ("operator", "medical_officer", "admin"):
        return
    raise AppError(status.HTTP_403_FORBIDDEN, "Insufficient permissions.", code="forbidden")


def assert_ai_history_access(db: Session, user: User, astronaut_id: str) -> Astronaut:
    """Enforce API_CONTRACT.md privacy rule for AI conversation history."""
    astronaut = db.get(Astronaut, astronaut_id)
    if astronaut is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut {astronaut_id} not found.", code="astronaut_not_found")

    if user.role == "astronaut":
        if user.astronaut_id != astronaut_id:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                "Astronaut users may only read their own AI history.",
                code="forbidden_astronaut_scope",
            )
        return astronaut

    if user.role in ("operator", "medical_officer", "admin"):
        if not astronaut.share_ai_history:
            raise AppError(
                status.HTTP_403_FORBIDDEN,
                f"Astronaut {astronaut_id} has not opted in to share AI history (share_ai_history=false).",
                code="ai_history_private",
            )
        return astronaut

    raise AppError(status.HTTP_403_FORBIDDEN, "Insufficient permissions.", code="forbidden")


def get_authenticated_device(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> Device:
    """Authenticate ``Authorization: Device <device_id>:<device_token>``."""
    if not authorization or not authorization.startswith("Device "):
        raise AppError(
            status.HTTP_401_UNAUTHORIZED,
            "Missing or invalid Device Authorization header.",
            code="missing_device_token",
        )
    cred = authorization[len("Device "):].strip()
    if ":" not in cred:
        raise AppError(
            status.HTTP_401_UNAUTHORIZED,
            "Malformed Device Authorization header; expected 'Device <device_id>:<token>'.",
            code="malformed_device_token",
        )
    device_id, raw_token = cred.split(":", 1)
    device = verify_device_credentials(db, device_id.strip(), raw_token.strip())
    if device is None:
        raise AppError(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid device credentials.",
            code="invalid_device_token",
        )
    return device
