"""Authentication endpoints (API_CONTRACT.md §2 — Auth)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from backend.app.database.session import get_db
from backend.app.deps import get_client_ip, get_current_user, require_roles
from backend.app.models.entities import User
from backend.app.schemas.api import (
    ChangePasswordRequest,
    LoginRequest,
    LogoutRequest,
    RecoveryIssueRequest,
    RecoveryIssueResponse,
    RecoveryResetRequest,
    RefreshRequest,
    TokenResponse,
)
from backend.app.services.auth import (
    change_user_password,
    issue_recovery_token,
    login_user,
    logout_session,
    reset_password_with_token,
    rotate_refresh_token,
)
from backend.app.services.serializers import serialize_user

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(
    body: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return login_user(
        db=db,
        username=body.username,
        password=body.password,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    body: RefreshRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return rotate_refresh_token(
        db=db,
        raw_refresh_token=body.refresh_token,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    body: LogoutRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    logout_session(db=db, raw_refresh_token=body.refresh_token, ip_address=get_client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict[str, Any]:
    return serialize_user(user)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    change_user_password(
        db=db,
        user=user,
        current_password=body.current_password,
        new_password=body.new_password,
        ip_address=get_client_ip(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/recovery/issue", response_model=RecoveryIssueResponse)
def recovery_issue(
    body: RecoveryIssueRequest,
    request: Request,
    admin: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    return issue_recovery_token(
        db=db,
        admin_user=admin,
        target_user_id=body.user_id,
        ip_address=get_client_ip(request),
    )


@router.post("/recovery/reset", status_code=status.HTTP_204_NO_CONTENT)
def recovery_reset(
    body: RecoveryResetRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    reset_password_with_token(
        db=db,
        username=body.username,
        reset_token=body.reset_token,
        new_password=body.new_password,
        ip_address=get_client_ip(request),
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
