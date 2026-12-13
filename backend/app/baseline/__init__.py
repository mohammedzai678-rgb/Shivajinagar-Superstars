"""Baseline learning & CUSUM trend analysis package."""
from backend.app.baseline.cusum import CUSUM_DECISION_H, CUSUM_SLACK_K, evaluate_cusum_epoch
from backend.app.baseline.engine import (
    build_downlink_baseline_payload,
    get_baseline_summary,
    get_or_create_personal_baseline,
    recompute_baseline,
    serialize_baseline_version,
)

__all__ = [
    "CUSUM_DECISION_H",
    "CUSUM_SLACK_K",
    "build_downlink_baseline_payload",
    "evaluate_cusum_epoch",
    "get_baseline_summary",
    "get_or_create_personal_baseline",
    "recompute_baseline",
    "serialize_baseline_version",
]
