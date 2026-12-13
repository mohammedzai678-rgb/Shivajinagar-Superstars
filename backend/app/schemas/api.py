"""Pydantic v2 request and response schemas for HW-2 REST & Wire Protocol."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


RoleLiteral = Literal["astronaut", "operator", "medical_officer", "admin"]
ReminderCategoryLiteral = Literal[
    "medication", "hydration", "exercise", "health_check", "sleep", "mission_task", "custom"
]
ReminderStatusLiteral = Literal[
    "scheduled", "due", "snoozed", "completed", "dismissed", "cancelled"
]
ReminderActionLiteral = Literal[
    "created", "updated", "fired", "dismissed", "snoozed", "completed", "cancelled"
]
ReminderRepeatLiteral = Literal["none", "daily", "interval"]


# ---- Auth ---------------------------------------------------------------

class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=256)


class RecoveryIssueRequest(BaseModel):
    user_id: int


class RecoveryIssueResponse(BaseModel):
    reset_token: str
    expires_at: str


class RecoveryResetRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    reset_token: str = Field(..., min_length=10)
    new_password: str = Field(..., min_length=8, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    full_name: str
    role: RoleLiteral
    astronaut_id: str | None = None
    is_active: bool
    created_at: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


# ---- Users & Astronauts -------------------------------------------------

class UserCreateRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    full_name: str = Field(..., min_length=1, max_length=128)
    role: RoleLiteral
    password: str = Field(..., min_length=8, max_length=256)
    astronaut_id: str | None = None


class UserPatchRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=128)
    role: RoleLiteral | None = None
    is_active: bool | None = None
    astronaut_id: str | None = None


class AstronautCreateRequest(BaseModel):
    astronaut_id: str | None = Field(default=None, max_length=32)
    full_name: str = Field(..., min_length=1, max_length=128)
    call_sign: str | None = Field(default=None, max_length=64)
    date_of_birth: str | None = Field(default=None, max_length=16)
    mission: str | None = Field(default=None, max_length=128)
    tz_offset_min: int | None = None
    share_ai_history: bool = False


class AstronautPatchRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=128)
    call_sign: str | None = Field(default=None, max_length=64)
    date_of_birth: str | None = Field(default=None, max_length=16)
    mission: str | None = Field(default=None, max_length=128)
    tz_offset_min: int | None = None
    share_ai_history: bool | None = None
    safety_net: dict[str, Any] | None = None


# ---- Devices & Telemetry ------------------------------------------------

class DeviceCreateRequest(BaseModel):
    device_id: str = Field(..., pattern=r"^HW2-[0-9A-Fa-f]{12}$")
    label: str | None = Field(default=None, max_length=128)

    @field_validator("device_id")
    @classmethod
    def _upper_device_id(cls, v: str) -> str:
        return v.upper()


class DeviceAssignRequest(BaseModel):
    astronaut_id: str | None = None


class ProtocolEnvelope(BaseModel):
    v: int = 1
    type: str
    msg_id: str
    seq: int = Field(default=0, ge=0)
    device_id: str
    astronaut_id: str | None = None
    ts_utc: str
    ts_ms: int = 0
    time_src: str = "rtc"
    source: str = "device"
    payload: dict[str, Any] = Field(default_factory=dict)


class DeviceAssistantRequest(BaseModel):
    request_id: str
    text: str = Field(..., min_length=1, max_length=1000)
    mode: str = "typed"
    want_audio: bool = False


# ---- Baselines, Alerts, SOS ---------------------------------------------

class BaselineReviewRequest(BaseModel):
    decision: Literal["approve", "reject"]
    note: str = Field(default="", max_length=2000)


class AlertAckRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class AlertReviewRequest(BaseModel):
    classification: Literal["true_positive", "false_positive", "artefact", "undetermined"]
    note: str = Field(default="", max_length=2000)


class SOSCreateRequest(BaseModel):
    event_id: str = Field(..., min_length=4, max_length=96)
    trigger: Literal["button", "touch", "mobile", "dashboard", "auto_fall"] = "mobile"
    triggered_at: str | None = None
    latest_vitals: dict[str, Any] | None = None
    motion: dict[str, Any] | None = None
    battery: dict[str, Any] | None = None
    session_id: str | None = None


class SOSAckRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class SOSResolveRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=2000)

    @field_validator("note")
    @classmethod
    def _non_blank(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Resolution note is mandatory and cannot be blank.")
        return cleaned


class SOSCancelRequest(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


# ---- Reminders & Crew Messages ------------------------------------------

class ReminderCreateRequest(BaseModel):
    reminder_id: str | None = None
    astronaut_id: str
    title: str = Field(..., min_length=1, max_length=200)
    category: ReminderCategoryLiteral = "custom"
    due_at: str
    repeat: ReminderRepeatLiteral = "none"
    repeat_interval_min: int = Field(default=0, ge=0, le=4_294_967_295)
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def interval_repeat_needs_interval(self) -> "ReminderCreateRequest":
        if self.repeat == "interval" and self.repeat_interval_min < 1:
            raise ValueError("repeat_interval_min must be at least 1 for interval reminders")
        return self


class ReminderPatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: ReminderCategoryLiteral | None = None
    due_at: str | None = None
    status: ReminderStatusLiteral | None = None
    repeat: ReminderRepeatLiteral | None = None
    repeat_interval_min: int | None = Field(default=None, ge=0, le=4_294_967_295)
    snooze_until: str | None = None
    notes: str | None = Field(default=None, max_length=2000)


class ReminderEventCreateRequest(BaseModel):
    event_id: str = Field(..., min_length=4, max_length=64)
    action: ReminderActionLiteral
    at: str | None = None
    snooze_until: str | None = None


class CrewMessageCreateRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    priority: Literal["normal", "urgent"] = "normal"


# ---- Assistant & Offline Sync -------------------------------------------

class AssistantAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    astronaut_id: str | None = None
    speak: bool = False
    channel: str = "app"


class SyncPushRequest(BaseModel):
    reminders: list[dict[str, Any]] = Field(default_factory=list)
    reminder_events: list[dict[str, Any]] = Field(default_factory=list)
    sos_events: list[dict[str, Any]] = Field(default_factory=list)
