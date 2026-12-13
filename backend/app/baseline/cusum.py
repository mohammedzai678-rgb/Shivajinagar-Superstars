"""Server-side Tabular CUSUM Trend Analyzer for subtle sustained physiological drift.

Detects sustained sub-threshold drift (e.g. 1.0-2.5 robust SD shift that stays
below the 3.0 SD instantaneous AMBER cut-off) over consecutive 60-second REST
epochs and raises an AMBER ``ALR-SRV-...`` alert with ``rule="cusum_trend"``.
"""
from __future__ import annotations

import secrets
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.alerts.engine import DEFAULT_METRIC_PARAMS, METRICS_ORDER, MetricName
from backend.app.models.entities import Alert, BaselineVersion, PersonalBaseline, iso_utc, utcnow

CUSUM_SLACK_K = 0.5
CUSUM_DECISION_H = 5.0


def evaluate_cusum_epoch(
    db: Session,
    astronaut_id: str,
    epoch_rest_values: dict[MetricName, float],
    device_id: str | None = None,
    session_id: str | None = None,
    source: str = "server",
) -> list[Alert]:
    """Update CUSUM accumulators for one valid 60-s REST epoch and return any newly raised trend alerts."""
    pb = db.get(PersonalBaseline, astronaut_id)
    if pb is None or pb.current_version_id is None:
        return []
    ver = db.get(BaselineVersion, pb.current_version_id)
    if ver is None or ver.review_status != "approved":
        return []

    state: dict[str, dict[str, float]] = dict(pb.cusum_state_json or {})
    raised_alerts: list[Alert] = []
    now = utcnow()
    ts_compact = now.strftime("%Y%m%dT%H%M%SZ")

    for m in METRICS_ORDER:
        if m not in epoch_rest_values:
            continue
        x = epoch_rest_values[m]
        rest_b = (ver.metrics_json or {}).get(m, {}).get("rest")
        if not isinstance(rest_b, dict) or rest_b.get("center") is None:
            continue

        p = DEFAULT_METRIC_PARAMS[m]
        scale = max(float(rest_b["scale"]), p.scale_floor)
        center = float(rest_b["center"])
        z = (float(x) - center) / scale

        m_acc = dict(state.get(m, {"s_pos": 0.0, "s_neg": 0.0}))
        if p.direction == "two-sided":
            s_pos = max(0.0, float(m_acc.get("s_pos", 0.0)) + (z - CUSUM_SLACK_K))
        else:
            s_pos = 0.0
        s_neg = max(0.0, float(m_acc.get("s_neg", 0.0)) + (-z - CUSUM_SLACK_K))

        if s_pos >= CUSUM_DECISION_H or s_neg >= CUSUM_DECISION_H:
            # Avoid duplicate open CUSUM alerts for the same (astronaut_id, metric)
            existing = db.scalar(
                select(Alert).where(
                    Alert.astronaut_id == astronaut_id,
                    Alert.metric == m,
                    Alert.rule == "cusum_trend",
                    Alert.status.in_(("open", "acknowledged")),
                )
            )
            if existing is None:
                direction_word = "upward" if s_pos >= CUSUM_DECISION_H else "downward"
                accum_val = max(s_pos, s_neg)
                alert_id = f"ALR-SRV-{astronaut_id}-{ts_compact}-{m}-{secrets.token_hex(2)}"
                reason = (
                    f"Server CUSUM detected sustained {direction_word} {m.upper()} drift "
                    f"(epoch {x:.1f}, z={z:+.2f}, cumulative={accum_val:.2f} >= {CUSUM_DECISION_H:.1f})"
                )
                al = Alert(
                    alert_id=alert_id,
                    astronaut_id=astronaut_id,
                    device_id=device_id,
                    session_id=session_id,
                    metric=m,
                    level="AMBER",
                    previous_level="GREEN",
                    kind="raised",
                    status="open",
                    rule="cusum_trend",
                    value=float(x),
                    z_score=round(z, 3),
                    baseline_json={
                        "center": center,
                        "scale": float(rest_b["scale"]),
                        "version": ver.version,
                        "activity_group": "rest",
                    },
                    activity="REST",
                    quality="GOOD",
                    reason=reason,
                    source=source,
                    events_history_json=[
                        {
                            "kind": "raised",
                            "level": "AMBER",
                            "value": float(x),
                            "z": round(z, 3),
                            "reason": reason,
                            "at": iso_utc(now),
                        }
                    ],
                    started_at=now,
                    updated_at=now,
                )
                db.add(al)
                raised_alerts.append(al)
            s_pos = 0.0
            s_neg = 0.0

        state[m] = {"s_pos": round(s_pos, 4), "s_neg": round(s_neg, 4)}

    pb.cusum_state_json = state
    db.flush()
    return raised_alerts
