"""PostgreSQL/SQLite implementation of ``ai.interfaces.AssistantDataProvider``."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional, Sequence

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ai.interfaces import (
    AssistantDataProvider,
    DataFact,
    Metric,
    ReminderInfo,
    SensorStatusInfo,
    SeriesSummary,
)
from backend.app.models.entities import (
    Astronaut,
    BaselineVersion,
    Device,
    PersonalBaseline,
    Reminder,
    SensorReading,
)


def _norm_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class SQLAssistantDataProvider(AssistantDataProvider):
    """Read-only provenance-tagged sensor & mission data provider for the AI assistant."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def astronaut_name(self, astronaut_id: str) -> Optional[str]:
        ast = self._db.get(Astronaut, astronaut_id)
        return ast.full_name if ast else None

    def latest_vitals(self, astronaut_id: str) -> Sequence[DataFact]:
        reading = self._db.scalar(
            select(SensorReading)
            .where(
                SensorReading.astronaut_id == astronaut_id,
                SensorReading.source != "simulator",
            )
            .order_by(SensorReading.ts_utc.desc())
            .limit(1)
        )
        if reading is None:
            return [
                DataFact(
                    label="Latest vitals",
                    value=None,
                    unit="",
                    quality="N/A",
                    measured_at=None,
                    source="sensor",
                    note="No genuine wearable telemetry recorded; simulated readings are excluded.",
                )
            ]

        src = "simulator" if reading.source == "simulator" else "sensor"
        sim_prefix = "SIMULATED reading; " if src == "simulator" else ""

        hr_val = reading.hr_v if (reading.hr_q == "GOOD" and reading.hr_v is not None) else None
        spo2_val = reading.spo2_v if (reading.spo2_q == "GOOD" and reading.spo2_v is not None) else None
        temp_val = reading.temp_v if (reading.temp_q == "GOOD" and reading.temp_v is not None) else None
        hr_note = (
            f"{sim_prefix}unreliable ({reading.hr_q})".strip("; ")
            if reading.hr_q != "GOOD" else sim_prefix.rstrip("; ")
        )
        spo2_note = (
            f"{sim_prefix}unreliable ({reading.spo2_q})"
            if reading.spo2_q != "GOOD" else f"{sim_prefix}uncalibrated optical estimate".strip("; ")
        )
        temp_note = (
            f"{sim_prefix}unreliable ({reading.temp_q}); skin temperature, not core"
            if reading.temp_q != "GOOD" else f"{sim_prefix}skin temperature, not core"
        )
        if reading.hr_z is not None:
            hr_note = f"{hr_note}; z-score {reading.hr_z:.2f}" if hr_note else f"z-score {reading.hr_z:.2f}"
        if reading.spo2_z is not None:
            spo2_note = f"{spo2_note}; z-score {reading.spo2_z:.2f}" if spo2_note else f"z-score {reading.spo2_z:.2f}"
        if reading.temp_z is not None:
            temp_note = f"{temp_note}; z-score {reading.temp_z:.2f}" if temp_note else f"z-score {reading.temp_z:.2f}"

        facts: list[DataFact] = [
            DataFact(
                label="Current heart rate",
                value=round(hr_val, 1) if hr_val is not None else None,
                unit="bpm",
                quality=reading.hr_q,
                measured_at=reading.ts_utc,
                source=src,
                note=hr_note,
            ),
            DataFact(
                label="Current SpO2",
                value=round(spo2_val, 1) if spo2_val is not None else None,
                unit="%",
                quality=reading.spo2_q,
                measured_at=reading.ts_utc,
                source=src,
                note=spo2_note,
            ),
            DataFact(
                label="Current skin temperature",
                value=round(temp_val, 2) if temp_val is not None else None,
                unit="°C",
                quality=reading.temp_q,
                measured_at=reading.ts_utc,
                source=src,
                note=temp_note,
            ),
            DataFact(
                label="Current activity",
                value=reading.activity,
                unit="",
                quality="GOOD",
                measured_at=reading.ts_utc,
                source=src,
                note=f"overall alert state: {reading.overall}",
            ),
        ]
        return facts

    def _compute_series_summary(
        self,
        astronaut_id: str,
        metric: Metric,
        start: datetime,
        end: datetime,
        rest_only: bool = False,
    ) -> SeriesSummary:
        s_utc = _norm_utc(start)
        e_utc = _norm_utc(end)

        stmt = select(SensorReading).where(
            SensorReading.astronaut_id == astronaut_id,
            SensorReading.ts_utc >= s_utc,
            SensorReading.ts_utc <= e_utc,
            SensorReading.source != "simulator",
        )
        if rest_only:
            stmt = stmt.where(SensorReading.activity == "REST")
        stmt = stmt.order_by(SensorReading.ts_utc.asc())
        rows = self._db.scalars(stmt).all()

        n_total = len(rows)
        src = "sensor"

        good_pairs: list[tuple[float, float]] = []
        for r in rows:
            if metric == "hr" and r.hr_q == "GOOD" and r.hr_v is not None:
                good_pairs.append((r.ts_utc.timestamp(), float(r.hr_v)))
            elif metric == "spo2" and r.spo2_q == "GOOD" and r.spo2_v is not None:
                good_pairs.append((r.ts_utc.timestamp(), float(r.spo2_v)))
            elif metric == "temp" and r.temp_q == "GOOD" and r.temp_v is not None:
                good_pairs.append((r.ts_utc.timestamp(), float(r.temp_v)))

        n_good = len(good_pairs)
        if n_good == 0:
            return SeriesSummary(
                metric=metric,
                start=s_utc,
                end=e_utc,
                n_total=n_total,
                n_good=0,
                first=None,
                last=None,
                minimum=None,
                maximum=None,
                mean=None,
                median=None,
                slope_per_hour=None,
                source=src,
            )

        vals = np.asarray([p[1] for p in good_pairs], dtype=np.float64)
        slope: float | None = None
        if n_good >= 2:
            t_hours = np.asarray([(p[0] - good_pairs[0][0]) / 3600.0 for p in good_pairs], dtype=np.float64)
            span_h = float(t_hours[-1] - t_hours[0])
            if span_h > 1e-6:
                t_centered = t_hours - float(np.mean(t_hours))
                v_centered = vals - float(np.mean(vals))
                denom = float(np.dot(t_centered, t_centered))
                if denom > 0:
                    slope = round(float(np.dot(t_centered, v_centered) / denom), 3)

        return SeriesSummary(
            metric=metric,
            start=s_utc,
            end=e_utc,
            n_total=n_total,
            n_good=n_good,
            first=round(float(vals[0]), 2),
            last=round(float(vals[-1]), 2),
            minimum=round(float(np.min(vals)), 2),
            maximum=round(float(np.max(vals)), 2),
            mean=round(float(np.mean(vals)), 2),
            median=round(float(np.median(vals)), 2),
            slope_per_hour=slope,
            source=src,
        )

    def series_summary(
        self, astronaut_id: str, metric: Metric, start: datetime, end: datetime
    ) -> SeriesSummary:
        return self._compute_series_summary(astronaut_id, metric, start, end, rest_only=False)

    def resting_summary(
        self, astronaut_id: str, metric: Metric, start: datetime, end: datetime
    ) -> SeriesSummary:
        return self._compute_series_summary(astronaut_id, metric, start, end, rest_only=True)

    def baseline_facts(self, astronaut_id: str) -> Sequence[DataFact]:
        pb = self._db.get(PersonalBaseline, astronaut_id)
        if pb is None or pb.current_version_id is None:
            status_str = pb.status if pb else "learning"
            return [
                DataFact(
                    label="Personal baseline status",
                    value=status_str,
                    unit="",
                    quality="N/A",
                    measured_at=pb.last_updated if pb else None,
                    source="baseline",
                    note="No approved personal baseline yet; safety-net limits active.",
                )
            ]

        ver = self._db.get(BaselineVersion, pb.current_version_id)
        if ver is None:
            return []

        facts: list[DataFact] = [
            DataFact(
                label="Personal baseline status",
                value=ver.status,
                unit="",
                quality="GOOD",
                measured_at=ver.reviewed_at or ver.created_at,
                source="baseline",
                note=f"version {ver.version}, confidence {ver.confidence:.2f}",
            )
        ]
        units = {"hr": "bpm", "spo2": "%", "temp": "°C"}
        labels = {
            "hr": "Resting heart-rate baseline",
            "spo2": "Resting SpO2 baseline",
            "temp": "Resting skin-temperature baseline",
        }
        for m in ("hr", "spo2", "temp"):
            rest = (ver.metrics_json or {}).get(m, {}).get("rest")
            if isinstance(rest, dict) and rest.get("center") is not None:
                facts.append(
                    DataFact(
                        label=labels[m],
                        value=float(rest["center"]),
                        unit=units[m],
                        quality="GOOD",
                        measured_at=ver.reviewed_at or ver.created_at,
                        source="baseline",
                        note=f"robust SD ±{rest['scale']} {units[m]} (n_epochs={rest.get('n_epochs', 0)})",
                    )
                )
        return facts

    def reminders(
        self,
        astronaut_id: str,
        statuses: Sequence[str] = ("scheduled", "due", "snoozed"),
    ) -> Sequence[ReminderInfo]:
        rows = self._db.scalars(
            select(Reminder)
            .where(
                Reminder.astronaut_id == astronaut_id,
                Reminder.status.in_(list(statuses)),
            )
            .order_by(Reminder.due_at.asc())
        ).all()
        return [
            ReminderInfo(
                reminder_id=r.reminder_id,
                title=r.title,
                category=r.category,
                due_at=r.due_at,
                status=r.status,
            )
            for r in rows
        ]

    def sensor_status(self, astronaut_id: str) -> Sequence[SensorStatusInfo]:
        infos: list[SensorStatusInfo] = []
        device = self._db.scalar(
            select(Device).where(Device.astronaut_id == astronaut_id).limit(1)
        )
        if device is None:
            return [
                SensorStatusInfo(
                    metric_or_sensor="device",
                    health="MISSING",
                    detail="No wearable device is currently assigned to this astronaut.",
                    since=None,
                )
            ]

        infos.append(
            SensorStatusInfo(
                metric_or_sensor="wearable_link",
                health="OK" if device.online else "ERROR",
                detail=(
                    f"Device {device.device_id} online (battery {device.battery_pct}%)"
                    if device.online
                    else f"Device {device.device_id} offline"
                ),
                since=device.last_seen_at,
            )
        )
        for sensor_name, sensor_state in (device.sensors_json or {}).items():
            infos.append(
                SensorStatusInfo(
                    metric_or_sensor=str(sensor_name),
                    health=str(sensor_state),
                    detail=f"Hardware self-test reported {sensor_state}",
                    since=device.last_seen_at,
                )
            )

        latest = self._db.scalar(
            select(SensorReading)
            .where(SensorReading.astronaut_id == astronaut_id)
            .order_by(SensorReading.ts_utc.desc())
            .limit(1)
        )
        if latest is not None:
            for m_name, q_val in (("hr", latest.hr_q), ("spo2", latest.spo2_q), ("temp", latest.temp_q)):
                infos.append(
                    SensorStatusInfo(
                        metric_or_sensor=m_name,
                        health=q_val,
                        detail=(
                            "Signal quality GOOD"
                            if q_val == "GOOD"
                            else f"Measurement marked unreliable ({q_val})"
                        ),
                        since=latest.ts_utc,
                    )
                )
        return infos
