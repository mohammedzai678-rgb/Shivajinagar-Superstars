"""Authentication, password hashing (bcrypt 5+), JWT, refresh rotation, and device tokens."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict
from datetime import timedelta
from typing import Any

import bcrypt
import jwt
from fastapi import status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.exceptions import AppError
from backend.app.models.entities import AuthSession, Device, User, iso_utc, utcnow
from backend.app.services.audit import record_audit
from backend.app.services.serializers import serialize_user

MIN_PASSWORD_LENGTH = 8

_rate_lock = threading.Lock()
_failed_login_timestamps: dict[str, list[float]] = defaultdict(list)


def clear_login_rate_limiter() -> None:
    """Clear in-memory rate-limit counters (used in test setup)."""
    with _rate_lock:
        _failed_login_timestamps.clear()


def _check_rate_limit(username: str) -> None:
    settings = get_settings()
    key = username.strip().lower()
    now_mono = time.monotonic()
    cutoff = now_mono - settings.LOGIN_WINDOW_SECONDS
    with _rate_lock:
        recent = [ts for ts in _failed_login_timestamps[key] if ts >= cutoff]
        _failed_login_timestamps[key] = recent
        if len(recent) >= settings.LOGIN_MAX_FAILURES:
            raise AppError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many failed login attempts. Try again after 5 minutes.",
                code="login_rate_limited",
            )


def _record_login_failure(username: str) -> None:
    key = username.strip().lower()
    with _rate_lock:
        _failed_login_timestamps[key].append(time.monotonic())


def _clear_login_failure_for_user(username: str) -> None:
    key = username.strip().lower()
    with _rate_lock:
        _failed_login_timestamps.pop(key, None)


def validate_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.",
            code="weak_password",
        )


def hash_password(password: str) -> str:
    validate_password_policy(password)
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_access_token(user: User) -> tuple[str, int]:
    settings = get_settings()
    now = utcnow()
    ttl_seconds = settings.ACCESS_TOKEN_TTL_MIN * 60
    exp = now + timedelta(seconds=ttl_seconds)
    payload: dict[str, Any] = {
        "sub": str(user.id),
        "username": user.username,
        "role": user.role,
        "astronaut_id": user.astronaut_id,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "jti": secrets.token_hex(8),
    }
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")
    return token, ttl_seconds


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
    except jwt.ExpiredSignatureError as exc:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Access token expired.", code="token_expired") from exc
    except jwt.InvalidTokenError as exc:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Invalid access token.", code="invalid_token") from exc

    if payload.get("type") != "access":
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Invalid token type.", code="invalid_token")
    return payload


def _create_refresh_session(
    db: Session,
    user: User,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, AuthSession]:
    settings = get_settings()
    raw_refresh = secrets.token_urlsafe(48)
    token_hash = sha256_hex(raw_refresh)
    now = utcnow()
    session_row = AuthSession(
        user_id=user.id,
        refresh_token_hash=token_hash,
        user_agent=(user_agent or "")[:256] or None,
        ip_address=ip_address,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_TTL_DAYS),
        created_at=now,
    )
    db.add(session_row)
    return raw_refresh, session_row


def login_user(
    db: Session,
    username: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    username_key = username.strip().lower()
    _check_rate_limit(username_key)

    user = db.scalar(select(User).where(User.username == username_key))
    now = utcnow()

    if user is not None:
        # Also check DB-backed failure window across restarts
        if (
            user.first_failed_login_at is not None
            and (now - user.first_failed_login_at).total_seconds() <= settings.LOGIN_WINDOW_SECONDS
            and user.failed_login_count >= settings.LOGIN_MAX_FAILURES
        ):
            raise AppError(
                status.HTTP_429_TOO_MANY_REQUESTS,
                "Too many failed login attempts. Try again after 5 minutes.",
                code="login_rate_limited",
            )

    if user is None or not verify_password(password, user.password_hash):
        _record_login_failure(username_key)
        if user is not None:
            if (
                user.first_failed_login_at is None
                or (now - user.first_failed_login_at).total_seconds() > settings.LOGIN_WINDOW_SECONDS
            ):
                user.first_failed_login_at = now
                user.failed_login_count = 1
            else:
                user.failed_login_count += 1
        record_audit(
            db,
            actor=username_key,
            action="login_failed",
            ip_address=ip_address,
            details={"reason": "invalid_credentials"},
        )
        db.commit()
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Invalid username or password.", code="invalid_credentials")

    if not user.is_active:
        record_audit(
            db,
            actor=user.username,
            actor_role=user.role,
            action="login_blocked_inactive",
            ip_address=ip_address,
        )
        db.commit()
        raise AppError(status.HTTP_403_FORBIDDEN, "User account is disabled.", code="account_disabled")

    user.failed_login_count = 0
    user.first_failed_login_at = None
    _clear_login_failure_for_user(username_key)

    access_token, expires_in = create_access_token(user)
    refresh_token, _ = _create_refresh_session(db, user, ip_address=ip_address, user_agent=user_agent)
    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="login_success",
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    db.commit()
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": serialize_user(user),
    }


def rotate_refresh_token(
    db: Session,
    raw_refresh_token: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    token_hash = sha256_hex(raw_refresh_token)
    session_row = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == token_hash))
    now = utcnow()

    if session_row is None:
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token.", code="invalid_refresh_token")

    if session_row.revoked_at is not None:
        # Revoke all active sessions for this user upon token reuse detection
        db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == session_row.user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        record_audit(
            db,
            actor=f"user_id:{session_row.user_id}",
            action="refresh_token_reuse_detected",
            target_type="user",
            target_id=str(session_row.user_id),
            ip_address=ip_address,
        )
        db.commit()
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Refresh token has been revoked.", code="revoked_refresh_token")

    if session_row.expires_at <= now:
        session_row.revoked_at = now
        db.commit()
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Refresh token expired.", code="expired_refresh_token")

    user = db.get(User, session_row.user_id)
    if user is None or not user.is_active:
        session_row.revoked_at = now
        db.commit()
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Account inactive or missing.", code="account_disabled")

    new_raw_refresh, new_session = _create_refresh_session(
        db, user, ip_address=ip_address, user_agent=user_agent
    )
    session_row.revoked_at = now
    session_row.replaced_by_hash = new_session.refresh_token_hash

    access_token, expires_in = create_access_token(user)
    db.commit()
    return {
        "access_token": access_token,
        "refresh_token": new_raw_refresh,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": serialize_user(user),
    }


def logout_session(db: Session, raw_refresh_token: str, ip_address: str | None = None) -> None:
    token_hash = sha256_hex(raw_refresh_token)
    session_row = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == token_hash))
    if session_row is not None and session_row.revoked_at is None:
        session_row.revoked_at = utcnow()
        user = db.get(User, session_row.user_id)
        record_audit(
            db,
            actor=user.username if user else f"user_id:{session_row.user_id}",
            actor_role=user.role if user else None,
            action="logout",
            target_type="user",
            target_id=str(session_row.user_id),
            ip_address=ip_address,
        )
        db.commit()


def change_user_password(
    db: Session,
    user: User,
    current_password: str,
    new_password: str,
    ip_address: str | None = None,
) -> None:
    if not verify_password(current_password, user.password_hash):
        record_audit(
            db,
            actor=user.username,
            actor_role=user.role,
            action="password_change_failed",
            ip_address=ip_address,
        )
        db.commit()
        raise AppError(status.HTTP_401_UNAUTHORIZED, "Current password is incorrect.", code="invalid_credentials")

    user.password_hash = hash_password(new_password)
    user.updated_at = utcnow()
    # Revoke existing refresh sessions on password change
    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=utcnow())
    )
    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="password_changed",
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    db.commit()


def issue_recovery_token(
    db: Session,
    admin_user: User,
    target_user_id: int,
    ip_address: str | None = None,
) -> dict[str, str]:
    settings = get_settings()
    target = db.get(User, target_user_id)
    if target is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "Target user not found.", code="user_not_found")

    raw_reset = secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(minutes=settings.RECOVERY_TOKEN_TTL_MIN)
    target.recovery_token_hash = sha256_hex(raw_reset)
    target.recovery_expires_at = expires_at
    target.updated_at = utcnow()

    record_audit(
        db,
        actor=admin_user.username,
        actor_role=admin_user.role,
        action="recovery_token_issued",
        target_type="user",
        target_id=str(target.id),
        ip_address=ip_address,
        details={"target_username": target.username, "expires_at": iso_utc(expires_at)},
    )
    db.commit()
    return {"reset_token": raw_reset, "expires_at": iso_utc(expires_at) or ""}


def reset_password_with_token(
    db: Session,
    username: str,
    reset_token: str,
    new_password: str,
    ip_address: str | None = None,
) -> None:
    validate_password_policy(new_password)
    user = db.scalar(select(User).where(User.username == username))
    now = utcnow()
    if (
        user is None
        or not user.recovery_token_hash
        or user.recovery_expires_at is None
        or user.recovery_expires_at <= now
    ):
        raise AppError(status.HTTP_400_BAD_REQUEST, "Invalid or expired recovery token.", code="invalid_recovery_token")

    candidate_hash = sha256_hex(reset_token)
    if not hmac.compare_digest(candidate_hash, user.recovery_token_hash):
        raise AppError(status.HTTP_400_BAD_REQUEST, "Invalid or expired recovery token.", code="invalid_recovery_token")

    user.password_hash = hash_password(new_password)
    user.recovery_token_hash = None
    user.recovery_expires_at = None
    user.failed_login_count = 0
    user.first_failed_login_at = None
    user.updated_at = now
    _clear_login_failure_for_user(username)

    db.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="password_recovery_completed",
        target_type="user",
        target_id=str(user.id),
        ip_address=ip_address,
    )
    db.commit()


def generate_device_token() -> tuple[str, str]:
    """Generate a 32-byte base64url device token and its SHA-256 hex digest."""
    raw = secrets.token_urlsafe(32)
    return raw, sha256_hex(raw)


def verify_device_credentials(db: Session, device_id: str, raw_token: str) -> Device | None:
    device = db.get(Device, device_id)
    if device is None:
        return None
    candidate_hash = sha256_hex(raw_token)
    if not hmac.compare_digest(candidate_hash, device.token_hash):
        return None
    return device
