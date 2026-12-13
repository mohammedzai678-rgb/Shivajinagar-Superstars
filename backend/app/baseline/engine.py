"""Personal Baseline Learning Engine (protocol/ALERT_ENGINE_SPEC.md §6).

Computes robust per-astronaut, per-(metric, activity_group) baselines from
60-second epochs using median and 1.4826 * MAD, with strict artefact/alert/SOS
exclusion, Iglewicz & Hoaglin modified z-score (> 3.5) outlier protection on
updates, and versioned medical-officer approval workflow.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.alerts.engine import DEFAULT_METRIC_PARAMS, METRICS_ORDER, MetricName, activity_to_group
from backend.app.config import get_settings
from backend.app.models.entities import (
    Alert,
    Astronaut,
    BaselineVersion,
    PersonalBaseline,
    SOSEvent,
    SensorReading,
    iso_utc,
    utcnow,
)

ACTIVITY_GROUPS: tuple[str, ...] = ("rest", "light", "active")
MIN_GOOD_PER_EPOCH = 45
MIN_TOUCH_SAMPLES_PER_EPOCH = 1
QUALIFIED_EPOCH_WEIGHT = 25.0
MIN_UNIFORM_ACTIVITY_RATIO = 0.60
OUTLIER_MODIFIED_Z_LIMIT = 3.5
EWMA_ALPHA = 0.05

# Priority weights per quality label when sensor is touched:
# High (GOOD) > Mid (WARMUP / IRREGULAR) > Low (LOW_PERFUSION / MOTION / SATURATED).
# Non-contact / disconnected / invalid states have weight 0.0 (completely neglected).
QUALITY_WEIGHTS: dict[str, float] = {
    "GOOD": 1.00,
    "WARMUP": 0.55,
    "IRREGULAR": 0.45,
    "LOW_PERFUSION": 0.15,
    "MOTION": 0.15,
    "SATURATED": 0.10,
    "NO_CONTACT": 0.0,
    "DISCONNECTED": 0.0,
    "STALE": 0.0,
    "INVALID": 0.0,
}

QUALITY_TIER: dict[str, str] = {
    "GOOD": "high",
    "WARMUP": "mid",
    "IRREGULAR": "mid",
    "LOW_PERFUSION": "low",
    "MOTION": "low",
    "SATURATED": "low",
}

METRIC_PLAUSIBLE_RANGE: dict[MetricName, tuple[float, float]] = {
    "hr": (28.0, 230.0),
    "spo2": (70.0, 100.0),
    "temp": (20.0, 43.0),
}


def quality_weight(metric: MetricName, quality: str | None, value: float | None) -> float:
    """Return sample contribution weight in [0.0, 1.0]; 0.0 when untouched or implausible."""
    if value is None or not quality:
        return 0.0
    q = quality.strip().upper()
    # Explicitly neglect no-touch SpO2 (and any non-contact channel)
    if q in ("NO_CONTACT", "DISCONNECTED", "STALE", "INVALID"):
        return 0.0
    w = QUALITY_WEIGHTS.get(q, 0.0)
    if w <= 0.0:
        return 0.0
    lo, hi = METRIC_PLAUSIBLE_RANGE[metric]
    if not (lo <= float(value) <= hi):
        return 0.0
    return w


def _weighted_median(values: list[float], weights: list[float]) -> float:
    """Compute weighted median; matches numpy.median exactly when weights are equal."""
    if not values:
        return 0.0
    if len(values) == 1:
        return float(values[0])
    pairs = sorted(zip(values, weights), key=lambda vw: vw[0])
    total_w = sum(w for _, w in pairs)
    if total_w <= 0.0:
        return float(np.median(values))
    half = 0.5 * total_w
    cum = 0.0
    for idx, (val, w) in enumerate(pairs):
        cum += w
        if cum > half + 1e-12:
            return float(val)
        if abs(cum - half) <= 1e-12 and idx + 1 < len(pairs):
            return float(0.5 * (val + pairs[idx + 1][0]))
    return float(pairs[-1][0])


def _overlaps_intervals(epoch_start_ts: int, epoch_end_ts: int, intervals: list[tuple[int, int]]) -> bool:
    for start_s, end_s in intervals:
        if start_s <= epoch_end_ts and end_s >= epoch_start_ts:
            return True
    return False


def _compute_ewma(values: list[float], alpha: float = EWMA_ALPHA) -> float:
    acc = values[0]
    for v in values[1:]:
        acc = alpha * v + (1.0 - alpha) * acc
    return acc


def serialize_baseline_version(ver: BaselineVersion | None) -> dict[str, Any] | None:
    if ver is None:
        return None
    return {
        "id": ver.id,
        "astronaut_id": ver.astronaut_id,
        "version": ver.version,
        "status": ver.status,
        "review_status": ver.review_status,
        "metrics": ver.metrics_json,
        "diff": ver.diff_json,
        "training_duration_s": ver.training_duration_s,
        "valid_observations": ver.valid_observations,
        "excluded_epochs": ver.excluded_epochs,
        "confidence": round(ver.confidence, 4),
        "simulated": ver.simulated,
        "reviewed_by": ver.reviewed_by,
        "reviewed_at": iso_utc(ver.reviewed_at),
        "review_note": ver.review_note,
        "created_at": iso_utc(ver.created_at),
    }


def build_downlink_baseline_payload(ver: BaselineVersion) -> dict[str, Any]:
    """Format an approved BaselineVersion as PROTOCOL.md §6.11 ``down/baseline`` payload."""
    wire_metrics: dict[str, Any] = {}
    for m in METRICS_ORDER:
        m_groups = (ver.metrics_json or {}).get(m, {})
        if m == "hr":
            wire_metrics[m] = {}
            for grp in ACTIVITY_GROUPS:
                g_val = m_groups.get(grp)
                if g_val:
                    wire_metrics[m][grp] = {
                        "center": g_val["center"],
                        "scale": g_val["scale"],
                        "n": g_val["n"],
                    }
                else:
                    wire_metrics[m][grp] = None
        else:
            wire_metrics[m] = {}
            for grp, g_val in m_groups.items():
                if g_val:
                    wire_metrics[m][grp] = {
                        "center": g_val["center"],
                        "scale": g_val["scale"],
                        "n": g_val["n"],
                    }
            if "rest" not in wire_metrics[m]:
                wire_metrics[m]["rest"] = None
    return {
        "astronaut_id": ver.astronaut_id,
        "version": ver.version,
        "status": ver.status,
        "approved_by": ver.reviewed_by or "system",
        "approved_at": iso_utc(ver.reviewed_at or ver.created_at),
        "confidence": round(ver.confidence, 4),
        "simulated": ver.simulated,
        "metrics": wire_metrics,
    }


def get_or_create_personal_baseline(db: Session, astronaut_id: str) -> PersonalBaseline:
    pb = db.get(PersonalBaseline, astronaut_id)
    if pb is None:
        pb = PersonalBaseline(
            astronaut_id=astronaut_id,
            status="learning",
            training_duration_s=0,
            valid_observations=0,
            confidence=0.0,
            simulated=False,
        )
        db.add(pb)
        db.flush()
    return pb


def get_baseline_summary(db: Session, astronaut_id: str) -> dict[str, Any]:
    pb = get_or_create_personal_baseline(db, astronaut_id)
    current = db.get(BaselineVersion, pb.current_version_id) if pb.current_version_id else None
    candidate = db.get(BaselineVersion, pb.candidate_version_id) if pb.candidate_version_id else None
    settings = get_settings()
    return {
        "astronaut_id": astronaut_id,
        "current": serialize_baseline_version(current),
        "candidate": serialize_baseline_version(candidate),
        "status": pb.status,
        "training_duration_s": pb.training_duration_s,
        "valid_observations": pb.valid_observations,
        "confidence": round(pb.confidence, 4),
        "simulated": pb.simulated,
        "learning_parameters": {
            "provisional_rest_epochs_min": settings.BASELINE_MIN_REST_PROVISIONAL,
            "established_rest_epochs_min": settings.BASELINE_MIN_REST_ESTABLISHED,
            "established_sessions_min": settings.BASELINE_MIN_SESSIONS_ESTABLISHED,
            "established_days_min": settings.BASELINE_MIN_DAYS_ESTABLISHED,
        },
        "last_updated": iso_utc(pb.last_updated),
        "version": current.version if current else 0,
    }


def recompute_baseline(
    db: Session,
    astronaut_id: str,
    allow_minor_auto_approve: bool = False,
    in_place_learning: bool = False,
) -> BaselineVersion:
    """Recompute personal baseline from stored sensor readings for ``astronaut_id``."""
    settings = get_settings()
    astronaut = db.get(Astronaut, astronaut_id)
    if astronaut is None:
        raise ValueError(f"Astronaut {astronaut_id} not found")

    pb = get_or_create_personal_baseline(db, astronaut_id)
    prev_approved = db.get(BaselineVersion, pb.current_version_id) if pb.current_version_id else None

    now = utcnow()
    now_ts = int(now.timestamp())

    # Build exclusion intervals from open / true_positive physiological alerts and SOS events
    min_valid_epoch_ts = 1577836800  # 2020-01-01T00:00:00Z (guard against unsynced 1970 uptime clocks)
    exclusion_intervals: list[tuple[int, int]] = []
    alerts = db.scalars(
        select(Alert).where(Alert.astronaut_id == astronaut_id)
    ).all()
    for al in alerts:
        # Sensor-contact / link notices are already gated per-sample via q == "GOOD"
        if al.rule in ("monitoring_degraded", "communication_lost", "low_battery"):
            continue
        if al.status in ("open", "acknowledged") or al.review_classification == "true_positive":
            if al.review_classification in ("false_positive", "artefact"):
                continue
            start_s = int(al.started_at.timestamp())
            if start_s < min_valid_epoch_ts:
                continue
            end_s = int(al.resolved_at.timestamp()) if al.resolved_at else now_ts
            if end_s >= start_s:
                exclusion_intervals.append((start_s, end_s))

    sos_rows = db.scalars(
        select(SOSEvent).where(SOSEvent.astronaut_id == astronaut_id)
    ).all()
    for sos in sos_rows:
        trig_ts = int(sos.triggered_at.timestamp())
        rec_ts = int(sos.received_at.timestamp()) if sos.received_at else trig_ts
        start_s = trig_ts if trig_ts >= min_valid_epoch_ts else max(min_valid_epoch_ts, rec_ts - 300)
        if sos.resolved_at is not None:
            end_s = int(sos.resolved_at.timestamp())
        elif sos.status == "cancel_requested" and sos.updated_at is not None:
            end_s = max(start_s, int(sos.updated_at.timestamp()))
        else:
            end_s = now_ts
        if start_s >= min_valid_epoch_ts and end_s >= start_s:
            exclusion_intervals.append((start_s, end_s))

    readings = db.scalars(
        select(SensorReading)
        .where(
            SensorReading.astronaut_id == astronaut_id,
            SensorReading.time_valid.is_(True),
        )
        .order_by(SensorReading.ts_utc.asc())
    ).all()

    has_real_readings = any(r.source != "simulator" for r in readings)
    if has_real_readings:
        usable_readings = [r for r in readings if r.source != "simulator"]
        simulated_flag = False
    else:
        usable_readings = list(readings)
        simulated_flag = any(r.source == "simulator" for r in usable_readings)

    # Group into 60-second UTC epochs
    epochs_map: dict[int, list[SensorReading]] = defaultdict(list)
    for r in usable_readings:
        ep_key = int(r.ts_utc.timestamp()) // 60
        epochs_map[ep_key].append(r)

    total_candidate_epochs = len(epochs_map)
    excluded_epochs = 0

    # Collect quality-weighted epoch values per (metric, group)
    epoch_medians: dict[tuple[MetricName, str], list[float]] = defaultdict(list)
    epoch_weights: dict[tuple[MetricName, str], list[float]] = defaultdict(list)
    touched_sample_counts: dict[tuple[MetricName, str], int] = defaultdict(int)
    tier_sample_counts: dict[tuple[MetricName, str, str], int] = defaultdict(int)
    qualified_epoch_counts: dict[tuple[MetricName, str], int] = defaultdict(int)
    touched_timestamps: set[int] = set()
    rest_sessions: set[str] = set()
    rest_days: set[str] = set()

    for ep_key in sorted(epochs_map.keys()):
        ep_rows = epochs_map[ep_key]
        ep_start = ep_key * 60
        ep_end = ep_start + 59

        # 1. Alert / SOS overlap exclusion
        if _overlaps_intervals(ep_start, ep_end, exclusion_intervals):
            excluded_epochs += 1
            continue

        n_rows = len(ep_rows)
        if n_rows == 0:
            continue

        # 2. Activity uniformity
        group_counts = Counter(activity_to_group(r.activity) for r in ep_rows)
        dom_group, dom_count = group_counts.most_common(1)[0]
        if (dom_count / n_rows) < MIN_UNIFORM_ACTIVITY_RATIO:
            excluded_epochs += 1
            continue

        any_metric_accepted = False
        any_metric_outlier = False

        for m in METRICS_ORDER:
            weighted_samples: list[tuple[float, float, str, int]] = []
            for r in ep_rows:
                if m == "hr":
                    raw_v, raw_q = r.hr_v, r.hr_q
                elif m == "spo2":
                    raw_v, raw_q = r.spo2_v, r.spo2_q
                else:
                    raw_v, raw_q = r.temp_v, r.temp_q
                w = quality_weight(m, raw_q, raw_v)
                if w > 0.0 and raw_v is not None:
                    q_key = (raw_q or "").strip().upper()
                    weighted_samples.append((float(raw_v), w, QUALITY_TIER.get(q_key, "low"), int(r.ts_utc.timestamp())))

            if len(weighted_samples) < MIN_TOUCH_SAMPLES_PER_EPOCH:
                continue

            vals = [s[0] for s in weighted_samples]
            wts = [s[1] for s in weighted_samples]
            ep_weight_sum = float(sum(wts))
            ep_med = _weighted_median(vals, wts)

            # 3. Iglewicz & Hoaglin modified z-score (> 3.5) outlier protection against approved baseline
            if prev_approved is not None:
                prev_m = (prev_approved.metrics_json or {}).get(m, {})
                prev_grp = prev_m.get(dom_group) if isinstance(prev_m, dict) else None
                if (
                    isinstance(prev_grp, dict)
                    and prev_grp.get("center") is not None
                    and int(prev_grp.get("n_epochs", 0)) >= settings.BASELINE_MIN_REST_PROVISIONAL
                ):
                    floor = DEFAULT_METRIC_PARAMS[m].scale_floor
                    denom = max(float(prev_grp["scale"]), floor)
                    mod_z = abs(ep_med - float(prev_grp["center"])) / denom
                    if mod_z > OUTLIER_MODIFIED_Z_LIMIT:
                        any_metric_outlier = True
                        continue

            epoch_medians[(m, dom_group)].append(ep_med)
            epoch_weights[(m, dom_group)].append(ep_weight_sum)
            touched_sample_counts[(m, dom_group)] += len(weighted_samples)
            for _, _, tier_name, ts_sec in weighted_samples:
                tier_sample_counts[(m, dom_group, tier_name)] += 1
                if dom_group == "rest":
                    touched_timestamps.add(ts_sec)
            if ep_weight_sum >= QUALIFIED_EPOCH_WEIGHT:
                qualified_epoch_counts[(m, dom_group)] += 1
            any_metric_accepted = True

            if dom_group == "rest":
                ep_dt = datetime.fromtimestamp(ep_start, tz=timezone.utc)
                rest_days.add(ep_dt.strftime("%Y-%m-%d"))
                for r in ep_rows:
                    if r.session_id:
                        rest_sessions.add(r.session_id)

        if any_metric_outlier or not any_metric_accepted:
            excluded_epochs += 1

    # Compute quality-weighted robust statistics per (metric, group)
    metrics_json: dict[str, dict[str, Any]] = {m: {} for m in METRICS_ORDER}
    for m in METRICS_ORDER:
        for grp in ACTIVITY_GROUPS:
            vals = epoch_medians.get((m, grp), [])
            wts = epoch_weights.get((m, grp), [])
            if not vals:
                metrics_json[m][grp] = None
                continue
            arr = np.asarray(vals, dtype=np.float64)
            center = _weighted_median(vals, wts)
            abs_devs = [abs(v - center) for v in vals]
            mad = _weighted_median(abs_devs, wts)
            scale = float(1.4826 * mad)
            p05 = float(np.percentile(arr, 5))
            p95 = float(np.percentile(arr, 95))
            ewma = _compute_ewma(vals)
            metrics_json[m][grp] = {
                "center": round(center, 3),
                "scale": round(scale, 3),
                "p05": round(p05, 3),
                "p95": round(p95, 3),
                "n_epochs": len(vals),
                "n_qualified_epochs": int(qualified_epoch_counts[(m, grp)]),
                "n": int(touched_sample_counts[(m, grp)]),
                "weighted_mass": round(float(sum(wts)), 2),
                "tiers": {
                    "high": int(tier_sample_counts[(m, grp, "high")]),
                    "mid": int(tier_sample_counts[(m, grp, "mid")]),
                    "low": int(tier_sample_counts[(m, grp, "low")]),
                },
                "ewma": round(ewma, 3),
            }

    n_rest_epochs = max(
        (
            metrics_json[m]["rest"]["n_qualified_epochs"]
            for m in METRICS_ORDER
            if metrics_json[m].get("rest") is not None
        ),
        default=0,
    )
    n_touched_rest_epochs = max(
        (
            metrics_json[m]["rest"]["n_epochs"]
            for m in METRICS_ORDER
            if metrics_json[m].get("rest") is not None
        ),
        default=0,
    )
    max_rest_weight = max(
        (
            float(metrics_json[m]["rest"]["weighted_mass"])
            for m in METRICS_ORDER
            if metrics_json[m].get("rest") is not None
        ),
        default=0.0,
    )
    n_sessions = max(len(rest_sessions), 1 if n_touched_rest_epochs > 0 else 0)
    n_days = len(rest_days)

    if n_rest_epochs < settings.BASELINE_MIN_REST_PROVISIONAL:
        status = "learning"
    elif (
        not simulated_flag
        and n_rest_epochs >= settings.BASELINE_MIN_REST_ESTABLISHED
        and n_sessions >= settings.BASELINE_MIN_SESSIONS_ESTABLISHED
        and n_days >= settings.BASELINE_MIN_DAYS_ESTABLISHED
    ):
        status = "established"
    else:
        status = "provisional"

    excluded_ratio = (excluded_epochs / total_candidate_epochs) if total_candidate_epochs > 0 else 0.0
    effective_rest_epochs = max(float(n_rest_epochs), max_rest_weight / float(MIN_GOOD_PER_EPOCH))
    if effective_rest_epochs <= 0.0:
        confidence = 0.0
    else:
        confidence = (
            min(1.0, effective_rest_epochs / 480.0)
            * (min(1.0, max(1, n_days) / 7.0) ** 0.5)
            * max(0.25, 1.0 - (excluded_ratio / 2.0))
        )

    # Compute diff against previous approved version
    diff_json: dict[str, Any] = {"deltas_in_scale_units": {}, "max_abs_delta_sd": 0.0, "status_changed": False}
    max_abs_delta = 0.0
    if prev_approved is not None:
        diff_json["previous_version"] = prev_approved.version
        diff_json["status_changed"] = status != prev_approved.status
        for m in METRICS_ORDER:
            diff_json["deltas_in_scale_units"][m] = {}
            for grp in ACTIVITY_GROUPS:
                old_g = (prev_approved.metrics_json or {}).get(m, {}).get(grp)
                new_g = metrics_json[m].get(grp)
                if isinstance(old_g, dict) and isinstance(new_g, dict):
                    denom = max(float(old_g["scale"]), DEFAULT_METRIC_PARAMS[m].scale_floor)
                    delta_sd = (float(new_g["center"]) - float(old_g["center"])) / denom
                    diff_json["deltas_in_scale_units"][m][grp] = round(delta_sd, 3)
                    max_abs_delta = max(max_abs_delta, abs(delta_sd))
        diff_json["max_abs_delta_sd"] = round(max_abs_delta, 3)

    # Next version number for this astronaut
    latest_ver_num = db.scalar(
        select(BaselineVersion.version)
        .where(BaselineVersion.astronaut_id == astronaut_id)
        .order_by(BaselineVersion.version.desc())
        .limit(1)
    )
    next_version = (latest_ver_num or 0) + 1

    valid_obs = sum(touched_sample_counts.values())
    training_duration_s = max(n_rest_epochs * 60, len(touched_timestamps))

    # Approval decision rule (API_CONTRACT.md §Baselines & ALERT_ENGINE_SPEC.md §6.7)
    auto_approve = False
    auto_reviewer: str | None = None
    if prev_approved is None and status == "provisional":
        auto_approve = True
        auto_reviewer = "system:auto_first_provisional"
    elif (
        allow_minor_auto_approve
        and prev_approved is not None
        and status == prev_approved.status
        and max_abs_delta <= 1.0
        and status in ("provisional", "established")
    ):
        auto_approve = True
        auto_reviewer = "system:auto_minor_update"

    review_status = "approved" if auto_approve else "pending_review"

    # Clear an older learning candidate when a newly computed baseline is auto-approved.
    # Otherwise the dashboard keeps showing a stale pending candidate after the
    # initial provisional baseline becomes the current approved version.
    if auto_approve and pb.candidate_version_id:
        old_candidate = db.get(BaselineVersion, pb.candidate_version_id)
        if old_candidate is not None and old_candidate.review_status == "pending_review":
            old_candidate.review_status = "superseded"
            old_candidate.reviewed_by = auto_reviewer
            old_candidate.reviewed_at = now
            old_candidate.review_note = f"Superseded by auto-approved baseline version {next_version}"

    # In-place continuous learning update (avoids creating a new version row every few seconds)
    if in_place_learning and not auto_approve and pb.candidate_version_id:
        existing_cand = db.get(BaselineVersion, pb.candidate_version_id)
        if existing_cand is not None and existing_cand.review_status == "pending_review":
            existing_cand.status = status
            existing_cand.metrics_json = metrics_json
            existing_cand.diff_json = diff_json
            existing_cand.training_duration_s = training_duration_s
            existing_cand.valid_observations = valid_obs
            existing_cand.excluded_epochs = excluded_epochs
            existing_cand.confidence = confidence
            existing_cand.simulated = simulated_flag
            pb.training_duration_s = training_duration_s
            pb.valid_observations = valid_obs
            pb.confidence = confidence
            pb.simulated = simulated_flag
            pb.last_updated = now
            if prev_approved is None:
                pb.status = status
            db.commit()
            db.refresh(existing_cand)
            return existing_cand

    # Supersede older pending_review versions if creating a new pending_review candidate
    if review_status == "pending_review" and pb.candidate_version_id:
        old_cand = db.get(BaselineVersion, pb.candidate_version_id)
        if old_cand and old_cand.review_status == "pending_review":
            old_cand.review_status = "superseded"

    new_ver = BaselineVersion(
        astronaut_id=astronaut_id,
        version=next_version,
        status=status,
        review_status=review_status,
        metrics_json=metrics_json,
        diff_json=diff_json,
        training_duration_s=training_duration_s,
        valid_observations=valid_obs,
        excluded_epochs=excluded_epochs,
        confidence=confidence,
        simulated=simulated_flag,
        reviewed_by=auto_reviewer,
        reviewed_at=now if auto_approve else None,
        review_note="Auto-approved first provisional baseline" if auto_approve else None,
        created_at=now,
    )
    db.add(new_ver)
    db.flush()

    pb.training_duration_s = training_duration_s
    pb.valid_observations = valid_obs
    pb.confidence = confidence
    pb.simulated = simulated_flag
    pb.last_updated = now
    if auto_approve:
        pb.current_version_id = new_ver.id
        pb.status = new_ver.status
        pb.candidate_version_id = None
    else:
        pb.candidate_version_id = new_ver.id
        if prev_approved is None:
            pb.status = new_ver.status

    db.commit()
    db.refresh(new_ver)
    return new_ver
