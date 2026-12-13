"""Vitals, Sessions, and Personal Baseline endpoints (API_CONTRACT.md §2)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.baseline.engine import (
    get_baseline_summary,
    recompute_baseline,
    serialize_baseline_version,
)
from backend.app.database.session import get_db
from backend.app.deps import (
    assert_astronaut_read_access,
    get_client_ip,
    get_current_user,
    require_roles,
)
from backend.app.exceptions import AppError
from backend.app.models.entities import (
    Astronaut,
    BaselineVersion,
    MonitoringSession,
    PersonalBaseline,
    SensorReading,
    User,
    iso_utc,
    parse_iso_utc,
    utcnow,
)
from backend.app.schemas.api import BaselineReviewRequest
from backend.app.services.audit import record_audit, record_mission_log
from backend.app.services.downlink import push_baseline_to_astronaut
from backend.app.services.serializers import contact_value_for_display, serialize_latest_reading, serialize_session
from backend.app.services.ws_hub import ws_hub

router = APIRouter(tags=["vitals", "baselines"])

BUCKET_SECONDS: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
}


def _choose_auto_bucket(span_s: float, n_rows: int) -> str:
    if n_rows <= 1500 and span_s <= 1800:
        return "raw"
    for name, sec in BUCKET_SECONDS.items():
        if (span_s / sec) <= 1500:
            return name
    return "1h"


def _build_vitals_analysis(rows: list[SensorReading], simulated_excluded: bool) -> dict[str, Any]:
    """Derive quality-gated medians, trends, and learned-baseline excursions in Python."""
    specs = {
        "hr": ("hr_v", "hr_q", "hr_z"),
        "spo2": ("spo2_v", "spo2_q", "spo2_z"),
        "temp": ("temp_v", "temp_q", "temp_z"),
    }
    metrics: dict[str, Any] = {}
    for name, (value_key, quality_key, z_key) in specs.items():
        usable = [
            row for row in rows
            if getattr(row, quality_key) == "GOOD" and getattr(row, value_key) is not None
        ]
        if not usable:
            metrics[name] = {
                "n_good": 0, "median": None, "minimum": None, "maximum": None,
                "latest": None, "trend_per_hour": None, "latest_z": None,
                "outside_baseline_count": 0,
            }
            continue

        values = [float(getattr(row, value_key)) for row in usable]
        times = [row.ts_utc.timestamp() for row in usable]
        mean_t = sum(times) / len(times)
        mean_v = sum(values) / len(values)
        denominator = sum((t - mean_t) ** 2 for t in times)
        slope_per_hour = (
            sum((t - mean_t) * (v - mean_v) for t, v in zip(times, values))
            / denominator * 3600.0
            if len(usable) > 1 and denominator > 0 else None
        )
        latest_z = getattr(usable[-1], z_key)
        outside_count = sum(
            1 for row in usable
            if getattr(row, z_key) is not None and abs(float(getattr(row, z_key))) >= 3.0
        )
        digits = 2 if name == "temp" else 1
        metrics[name] = {
            "n_good": len(usable),
            "median": round(median(values), digits),
            "minimum": round(min(values), digits),
            "maximum": round(max(values), digits),
            "latest": round(values[-1], digits),
            "trend_per_hour": round(slope_per_hour, digits) if slope_per_hour is not None else None,
            "latest_z": round(float(latest_z), 2) if latest_z is not None else None,
            "outside_baseline_count": outside_count,
        }
    return {
        "method": "GOOD-quality Python series analysis with least-squares trend and learned-baseline z-scores",
        "hardware_samples_inspected": len(rows),
        "simulated_excluded": simulated_excluded,
        "metrics": metrics,
    }


@router.get("/astronauts/{astronaut_id}/vitals/latest")
def get_latest_vitals(
    astronaut_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    assert_astronaut_read_access(user, astronaut_id)
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    latest = db.scalar(
        select(SensorReading)
        .where(SensorReading.astronaut_id == astronaut_id)
        .order_by(SensorReading.ts_utc.desc())
        .limit(1)
    )
    if latest is None:
        return {
            "astronaut_id": astronaut_id,
            "device_id": None,
            "ts_utc": None,
            "age_s": None,
            "source": None,
            "simulated": False,
            "overall": "UNRELIABLE",
            "hr": {"v": None, "q": "STALE", "state": "UNRELIABLE", "z": None, "reliable": False},
            "spo2": {"v": None, "q": "STALE", "state": "UNRELIABLE", "z": None, "reliable": False},
            "temp": {"v": None, "q": "STALE", "state": "UNRELIABLE", "z": None, "reliable": False},
            "motion": {"activity": "UNKNOWN", "enmo_mg": None},
        }
    return serialize_latest_reading(latest)


@router.get("/astronauts/{astronaut_id}/vitals")
def query_vitals(
    astronaut_id: str,
    from_ts: str | None = Query(default=None, alias="from"),
    to_ts: str | None = Query(default=None, alias="to"),
    bucket: str = Query(default="auto"),
    limit: int = Query(default=5000, ge=1, le=5000),
    include_simulated: bool = Query(default=True),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    assert_astronaut_read_access(user, astronaut_id)
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    valid_buckets = {"raw", "1m", "5m", "15m", "1h", "auto"}
    if bucket not in valid_buckets:
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            f"Invalid bucket '{bucket}'; expected one of {sorted(valid_buckets)}.",
            code="invalid_bucket",
        )

    now = utcnow()
    end_dt = parse_iso_utc(to_ts) if to_ts else now
    start_dt = parse_iso_utc(from_ts) if from_ts else (end_dt - timedelta(hours=1))

    span_s = max(1.0, (end_dt - start_dt).total_seconds())
    filters = [
        SensorReading.astronaut_id == astronaut_id,
        SensorReading.ts_utc >= start_dt,
        SensorReading.ts_utc <= end_dt,
    ]
    if not include_simulated:
        filters.append(SensorReading.source != "simulator")
    raw_total: int | None = None
    if bucket == "raw":
        raw_total = int(db.scalar(select(func.count(SensorReading.id)).where(*filters)) or 0)
        rows = db.scalars(
            select(SensorReading)
            .where(*filters)
            .order_by(SensorReading.ts_utc.desc())
            .limit(limit)
        ).all()
        rows.reverse()
        resolved_bucket = "raw"
    else:
        rows = db.scalars(
            select(SensorReading)
            .where(*filters)
            .order_by(SensorReading.ts_utc.asc())
        ).all()
        resolved_bucket = _choose_auto_bucket(span_s, len(rows)) if bucket == "auto" else bucket

    if resolved_bucket == "raw":
        total = raw_total if raw_total is not None else len(rows)
        rows = rows[-limit:]
        points = []
        for r in rows:
            hr_good = r.hr_q == "GOOD" and r.hr_v is not None
            spo2_good = r.spo2_q == "GOOD" and r.spo2_v is not None
            temp_good = r.temp_q == "GOOD" and r.temp_v is not None
            n_good_metrics = int(hr_good and spo2_good and temp_good)
            points.append(
                {
                    "t": iso_utc(r.ts_utc),
                    "session_id": r.session_id,
                    "hr": r.hr_v if hr_good else None,
                    "hr_raw": r.hr_v,
                    "hr_q": r.hr_q,
                    "hr_z": r.hr_z,
                    "hr_min": r.hr_v if hr_good else None,
                    "hr_max": r.hr_v if hr_good else None,
                    "spo2": r.spo2_v if spo2_good else None,
                    "spo2_trend_v": r.spo2_v,
                    "spo2_raw": contact_value_for_display(r.spo2_v, r.spo2_q),
                    "spo2_q": r.spo2_q,
                    "spo2_z": contact_value_for_display(r.spo2_z, r.spo2_q),
                    "temp": r.temp_v if temp_good else None,
                    "temp_sensor_v": r.temp_v,
                    "temp_raw": contact_value_for_display(r.temp_v, r.temp_q),
                    "temp_q": r.temp_q,
                    "temp_z": contact_value_for_display(r.temp_z, r.temp_q),
                    "enmo_mg": r.enmo_mg,
                    "activity": r.activity,
                    "overall": r.overall,
                    "source": r.source,
                    "time_valid": r.time_valid,
                    "n": 1,
                    "n_good": 1 if (hr_good or spo2_good or temp_good) else 0,
                    "quality_ratio": 1.0 if n_good_metrics else round((int(hr_good) + int(spo2_good) + int(temp_good)) / 3.0, 3),
                }
            )
        return {
            "bucket": "raw",
            "count": total,
            "returned": len(points),
            "points": points,
            "analysis": _build_vitals_analysis(rows, simulated_excluded=not include_simulated),
        }

    sec = BUCKET_SECONDS[resolved_bucket]
    grouped: dict[int, list[SensorReading]] = defaultdict(list)
    for r in rows:
        b_key = (int(r.ts_utc.timestamp()) // sec) * sec
        grouped[b_key].append(r)

    points = []
    for b_ts in sorted(grouped.keys()):
        grp = grouped[b_ts]
        n = len(grp)
        # Aggregates strictly use GOOD readings only (API_CONTRACT.md §Vitals)
        good_hr = [float(r.hr_v) for r in grp if r.hr_q == "GOOD" and r.hr_v is not None]
        good_spo2 = [float(r.spo2_v) for r in grp if r.spo2_q == "GOOD" and r.spo2_v is not None]
        good_temp = [float(r.temp_v) for r in grp if r.temp_q == "GOOD" and r.temp_v is not None]
        enmos = [float(r.enmo_mg) for r in grp if r.enmo_mg is not None]

        # A sample counts toward n_good only when all physiological channels passed quality gating
        n_good = sum(
            1
            for r in grp
            if (r.hr_q == "GOOD" and r.hr_v is not None)
            and (r.spo2_q == "GOOD" and r.spo2_v is not None)
            and (r.temp_q == "GOOD" and r.temp_v is not None)
        )
        b_dt = datetime.fromtimestamp(b_ts, tz=timezone.utc)
        points.append(
            {
                "t": iso_utc(b_dt),
                "hr": round(sum(good_hr) / len(good_hr), 2) if good_hr else None,
                "hr_min": round(min(good_hr), 2) if good_hr else None,
                "hr_max": round(max(good_hr), 2) if good_hr else None,
                "spo2": round(sum(good_spo2) / len(good_spo2), 2) if good_spo2 else None,
                "temp": round(sum(good_temp) / len(good_temp), 2) if good_temp else None,
                "enmo_mg": round(sum(enmos) / len(enmos), 2) if enmos else None,
                "n": n,
                "n_good": n_good,
                "hr_n_good": len(good_hr),
                "spo2_n_good": len(good_spo2),
                "temp_n_good": len(good_temp),
                "quality_ratio": round(n_good / n, 4) if n > 0 else 0.0,
            }
        )
    return {
        "bucket": resolved_bucket,
        "points": points,
        "analysis": _build_vitals_analysis(rows, simulated_excluded=not include_simulated),
    }


@router.get("/astronauts/{astronaut_id}/sessions")
def list_sessions(
    astronaut_id: str,
    limit: int = Query(default=50, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    assert_astronaut_read_access(user, astronaut_id)
    rows = db.scalars(
        select(MonitoringSession)
        .where(MonitoringSession.astronaut_id == astronaut_id)
        .order_by(MonitoringSession.started_at.desc())
        .limit(limit)
    ).all()
    return [serialize_session(s) for s in rows]


# ---- Baselines ----------------------------------------------------------

@router.get("/astronauts/{astronaut_id}/baseline")
def get_baseline(
    astronaut_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    assert_astronaut_read_access(user, astronaut_id)
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")
    summary = get_baseline_summary(db, astronaut_id)
    db.commit()
    return summary


@router.get("/astronauts/{astronaut_id}/baseline/versions")
def list_baseline_versions(
    astronaut_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    assert_astronaut_read_access(user, astronaut_id)
    rows = db.scalars(
        select(BaselineVersion)
        .where(BaselineVersion.astronaut_id == astronaut_id)
        .order_by(BaselineVersion.version.desc())
    ).all()
    return [serialize_baseline_version(v) for v in rows if v is not None]  # type: ignore[misc]


@router.post("/astronauts/{astronaut_id}/baseline/recompute")
def trigger_baseline_recompute(
    astronaut_id: str,
    request: Request,
    user: User = Depends(require_roles("medical_officer", "admin")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if db.get(Astronaut, astronaut_id) is None:
        raise AppError(status.HTTP_404_NOT_FOUND, f"Astronaut '{astronaut_id}' not found.", code="astronaut_not_found")

    new_ver = recompute_baseline(db, astronaut_id=astronaut_id, allow_minor_auto_approve=False)
    record_audit(
        db,
        actor=user.username,
        actor_role=user.role,
        action="baseline_recomputed",
        target_type="baseline_version",
        target_id=str(new_ver.id),
        ip_address=get_client_ip(request),
        details={
            "astronaut_id": astronaut_id,
            "version": new_ver.version,
            "status": new_ver.status,
            "review_status": new_ver.review_status,
        },
    )
    if new_ver.review_status == "approved":
        push_baseline_to_astronaut(db, astronaut_id)

    db.commit()
    summary = get_baseline_summary(db, astronaut_id)
    ws_hub.broadcast_from_thread(
        msg_type="baseline",
        data=summary,
        astronaut_id=astronaut_id,
        source="server",
    )
    return serialize_baseline_version(new_ver) or {}


@router.post("/baseline-versions/{version_id}/review")
def review_baseline_version(
    version_id: int,
    body: BaselineReviewRequest,
    request: Request,
    medical_officer: User = Depends(require_roles("medical_officer")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ver = db.get(BaselineVersion, version_id)
    if ver is None:
        raise AppError(status.HTTP_404_NOT_FOUND, "Baseline version not found.", code="baseline_not_found")

    if ver.status == "learning" and body.decision == "approve":
        raise AppError(
            status.HTTP_400_BAD_REQUEST,
            "Cannot approve a baseline still in 'learning' status (< 30 valid rest epochs).",
            code="baseline_insufficient_data",
        )

    now = utcnow()
    pb = db.get(PersonalBaseline, ver.astronaut_id)

    if body.decision == "approve":
        ver.review_status = "approved"
        ver.reviewed_by = medical_officer.username
        ver.reviewed_at = now
        ver.review_note = body.note
        if pb is not None:
            pb.current_version_id = ver.id
            if pb.candidate_version_id == ver.id:
                pb.candidate_version_id = None
            pb.status = ver.status
            pb.confidence = ver.confidence
            pb.last_updated = now
        push_baseline_to_astronaut(db, ver.astronaut_id)
        record_mission_log(
            db,
            category="baseline",
            astronaut_id=ver.astronaut_id,
            summary=f"Baseline v{ver.version} ({ver.status}) approved by {medical_officer.username}",
            created_by=medical_officer.username,
        )
    else:
        ver.review_status = "rejected"
        ver.reviewed_by = medical_officer.username
        ver.reviewed_at = now
        ver.review_note = body.note
        if pb is not None and pb.candidate_version_id == ver.id:
            pb.candidate_version_id = None
            pb.last_updated = now

    record_audit(
        db,
        actor=medical_officer.username,
        actor_role=medical_officer.role,
        action=f"baseline_{body.decision}d",
        target_type="baseline_version",
        target_id=str(ver.id),
        ip_address=get_client_ip(request),
        details={"astronaut_id": ver.astronaut_id, "version": ver.version, "note": body.note},
    )
    db.commit()

    summary = get_baseline_summary(db, ver.astronaut_id)
    ws_hub.broadcast_from_thread(
        msg_type="baseline",
        data=summary,
        astronaut_id=ver.astronaut_id,
        source="server",
    )
    return serialize_baseline_version(ver) or {}
