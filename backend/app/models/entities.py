"""Structured ORM models for all 20 HW-2 tables (PostgreSQL 16 + SQLite compatible)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.database.session import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso_utc(raw: str | datetime) -> datetime:
    if isinstance(raw, datetime):
        if raw.tzinfo is None:
            return raw.replace(tzinfo=timezone.utc)
        return raw.astimezone(timezone.utc)
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC DateTime across PostgreSQL and SQLite."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


BigIntPK = Integer().with_variant(BigInteger(), "postgresql")


class Astronaut(Base):
    __tablename__ = "astronauts"

    astronaut_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    call_sign: Mapped[str | None] = mapped_column(String(64), nullable=True)
    date_of_birth: Mapped[str | None] = mapped_column(String(16), nullable=True)
    mission: Mapped[str | None] = mapped_column(String(128), nullable=True)
    tz_offset_min: Mapped[int] = mapped_column(Integer, default=330, nullable=False)
    share_ai_history: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    safety_net_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reminder_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_failed_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    recovery_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    recovery_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    replaced_by_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class Device(Base):
    __tablename__ = "devices"

    device_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    online: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    monitoring: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    current_session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    fw_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    battery_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    battery_mv: Mapped[int | None] = mapped_column(Integer, nullable=True)
    battery_charging: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    battery_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transport: Mapped[str | None] = mapped_column(String(16), nullable=True)
    time_src: Mapped[str | None] = mapped_column(String(24), nullable=True)
    sensors_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    outbox_depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    baseline_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    comm_lost_alert_id: Mapped[str | None] = mapped_column(String(96), nullable=True)
    downlink_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class MonitoringSession(Base):
    __tablename__ = "monitoring_sessions"

    session_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    device_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False, index=True
    )
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    samples_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sensors_ok_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="device", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False)


class SensorReading(Base):
    __tablename__ = "sensor_readings"
    __table_args__ = (
        UniqueConstraint("device_id", "ts_utc", name="uq_sensor_readings_device_ts"),
        Index("ix_sensor_readings_astronaut_ts", "astronaut_id", "ts_utc"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True
    )
    session_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    ts_utc: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    ts_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    hr_v: Mapped[float | None] = mapped_column(Float, nullable=True)
    hr_q: Mapped[str] = mapped_column(String(24), default="INVALID", nullable=False)
    hr_state: Mapped[str] = mapped_column(String(16), default="UNRELIABLE", nullable=False)
    hr_z: Mapped[float | None] = mapped_column(Float, nullable=True)

    spo2_v: Mapped[float | None] = mapped_column(Float, nullable=True)
    spo2_q: Mapped[str] = mapped_column(String(24), default="INVALID", nullable=False)
    spo2_state: Mapped[str] = mapped_column(String(16), default="UNRELIABLE", nullable=False)
    spo2_z: Mapped[float | None] = mapped_column(Float, nullable=True)
    spo2_calibrated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    temp_v: Mapped[float | None] = mapped_column(Float, nullable=True)
    temp_q: Mapped[str] = mapped_column(String(24), default="INVALID", nullable=False)
    temp_state: Mapped[str] = mapped_column(String(16), default="UNRELIABLE", nullable=False)
    temp_z: Mapped[float | None] = mapped_column(Float, nullable=True)
    temp_site: Mapped[str] = mapped_column(String(16), default="skin", nullable=False)

    activity: Mapped[str] = mapped_column(String(16), default="UNKNOWN", nullable=False)
    enmo_mg: Mapped[float | None] = mapped_column(Float, nullable=True)
    gyro_dps: Mapped[float | None] = mapped_column(Float, nullable=True)
    pitch: Mapped[float | None] = mapped_column(Float, nullable=True)
    roll: Mapped[float | None] = mapped_column(Float, nullable=True)
    impact: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    still_s: Mapped[int | None] = mapped_column(Integer, nullable=True)

    ppg_pi: Mapped[float | None] = mapped_column(Float, nullable=True)
    ppg_ir_dc: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ppg_red_dc: Mapped[int | None] = mapped_column(Integer, nullable=True)

    overall: Mapped[str] = mapped_column(String(16), default="UNRELIABLE", nullable=False)
    battery_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    acq_lat_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    source: Mapped[str] = mapped_column(String(24), default="device", nullable=False)
    time_src: Mapped[str] = mapped_column(String(24), default="rtc", nullable=False)
    time_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sync_status: Mapped[str] = mapped_column(String(16), default="live", nullable=False)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class BaselineVersion(Base):
    __tablename__ = "baseline_versions"
    __table_args__ = (
        UniqueConstraint("astronaut_id", "version", name="uq_baseline_versions_astronaut_ver"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    astronaut_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    metrics_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    diff_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    training_duration_s: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valid_observations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    excluded_epochs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class PersonalBaseline(Base):
    __tablename__ = "personal_baselines"

    astronaut_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="CASCADE"), primary_key=True
    )
    current_version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("baseline_versions.id", ondelete="SET NULL"), nullable=True
    )
    candidate_version_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("baseline_versions.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), default="learning", nullable=False)
    training_duration_s: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    valid_observations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    cusum_state_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    last_updated: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Alert(Base):
    __tablename__ = "alerts"

    alert_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    device_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("devices.device_id", ondelete="SET NULL"), nullable=True, index=True
    )
    session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    metric: Mapped[str] = mapped_column(String(24), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    previous_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="open", nullable=False, index=True)
    rule: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    z_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    baseline_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    activity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quality: Mapped[str | None] = mapped_column(String(24), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="device", nullable=False)
    events_history_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ack_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_classification: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class SOSEvent(Base):
    __tablename__ = "sos_events"

    event_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    device_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("devices.device_id", ondelete="SET NULL"), nullable=True, index=True
    )
    session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    trigger: Mapped[str] = mapped_column(String(24), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    acknowledged_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    ack_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    latest_vitals_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    motion_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    battery_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    source: Mapped[str] = mapped_column(String(24), default="device", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status_history_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class Reminder(Base):
    __tablename__ = "reminders"

    reminder_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    astronaut_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), default="scheduled", nullable=False, index=True)
    repeat: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    repeat_interval_min: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    snooze_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class ReminderEvent(Base):
    __tablename__ = "reminder_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    reminder_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("reminders.reminder_id", ondelete="CASCADE"), nullable=False, index=True
    )
    astronaut_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    snooze_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="server", nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class CrewMessage(Base):
    __tablename__ = "crew_messages"

    message_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    astronaut_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender: Mapped[str] = mapped_column(String(128), nullable=False)
    sender_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[str] = mapped_column(String(16), default="normal", nullable=False)
    # Legacy broker/HTTP transport flag retained for compatibility; LCD receipt is explicit below.
    delivered_mqtt: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lcd_received_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class AIConversation(Base):
    __tablename__ = "ai_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(96), unique=True, index=True, nullable=False)
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    asked_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    channel: Mapped[str] = mapped_column(String(24), default="app", nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str] = mapped_column(String(64), nullable=False)
    data_facts_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    sources_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list, nullable=False)
    model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    used_llm: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    latency_ms_json: Mapped[dict[str, float]] = mapped_column(JSON, default=dict, nullable=False)
    audio_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class DeviceHealth(Base):
    __tablename__ = "device_health"
    __table_args__ = (Index("ix_device_health_device_ts", "device_id", "ts_utc"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    ts_utc: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    online: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    fw_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    uptime_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heap_free: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    transport: Mapped[str | None] = mapped_column(String(16), nullable=True)
    battery_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    battery_mv: Mapped[int | None] = mapped_column(Integer, nullable=True)
    battery_charging: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sensors_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    time_src: Mapped[str | None] = mapped_column(String(24), nullable=True)
    monitoring: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    outbox_depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    baseline_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class MissionLog(Base):
    __tablename__ = "mission_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    astronaut_id: Mapped[str | None] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="SET NULL"), nullable=True, index=True
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="info", nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(96), nullable=False, index=True)
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(96), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class ResearchDocument(Base):
    __tablename__ = "research_documents"

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    authors_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200), nullable=True)
    doi: Mapped[str | None] = mapped_column(String(128), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_type: Mapped[str] = mapped_column(String(32), nullable=False)
    topics_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    supports_features_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    license: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    chunk_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    source_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("research_documents.source_id", ondelete="CASCADE"), nullable=False, index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section: Mapped[str | None] = mapped_column(String(200), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class ExercisePlan(Base):
    __tablename__ = "exercise_plans"

    exercise_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    astronaut_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("astronauts.astronaut_id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    image_filename: Mapped[str] = mapped_column(String(96), nullable=False, unique=True)
    image_mime: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)


class IngestDedup(Base):
    __tablename__ = "ingest_dedup"

    dedup_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    device_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    msg_type: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False, index=True)
