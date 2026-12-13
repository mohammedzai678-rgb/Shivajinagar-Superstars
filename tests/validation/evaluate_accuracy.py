"""Reference-device accuracy and Bland-Altman validation calculator for HW-2.

Computes paired error statistics (Bias, MAE, RMSE, Bland-Altman 95% Limits of Agreement,
and Signal-Quality Exclusion Rate) for Heart Rate, SpO2, and Skin Temperature, plus
4-class confusion matrix, Macro-F1, and Cohen's kappa for MPU6050 activity labels.

Usage on bench CSV recordings:
    python tests/validation/evaluate_accuracy.py --csv path/to/paired_trial.csv --out results.json

IMPORTANT: Do not run this on synthetic data to claim hardware accuracy. Only populate
bench reports from real paired physical reference-device trials per VALIDATION_PROTOCOL.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

ACTIVITY_CLASSES = ("REST", "LIGHT", "MODERATE", "VIGOROUS")


@dataclass(frozen=True)
class ContinuousValidationResult:
    metric: str
    unit: str
    n_total: int
    n_good_paired: int
    exclusion_rate_pct: float
    bias: float | None
    mae: float | None
    rmse: float | None
    sd_diff: float | None
    loa_lower_95: float | None
    loa_upper_95: float | None


@dataclass(frozen=True)
class ActivityValidationResult:
    classes: tuple[str, ...]
    n_paired: int
    accuracy: float | None
    macro_f1: float | None
    cohens_kappa: float | None
    confusion_matrix: dict[str, dict[str, int]]


def evaluate_continuous(
    metric: str,
    unit: str,
    ref_values: Sequence[float | None],
    hw2_values: Sequence[float | None],
    qualities: Sequence[str],
) -> ContinuousValidationResult:
    """Compute quality-gated error & Bland-Altman agreement statistics."""
    if not (len(ref_values) == len(hw2_values) == len(qualities)):
        raise ValueError("ref_values, hw2_values, and qualities must have identical length")

    n_total = len(qualities)
    if n_total == 0:
        return ContinuousValidationResult(metric, unit, 0, 0, 0.0, None, None, None, None, None, None)

    n_good_raw = sum(1 for q, y in zip(qualities, hw2_values) if q == "GOOD" and y is not None)
    exclusion_rate_pct = 100.0 * (n_total - n_good_raw) / n_total

    diffs: list[float] = []
    for x, y, q in zip(ref_values, hw2_values, qualities):
        if q == "GOOD" and x is not None and y is not None and math.isfinite(x) and math.isfinite(y):
            diffs.append(float(y) - float(x))

    m = len(diffs)
    if m == 0:
        return ContinuousValidationResult(
            metric, unit, n_total, 0, round(exclusion_rate_pct, 3), None, None, None, None, None, None
        )

    bias = sum(diffs) / m
    mae = sum(abs(d) for d in diffs) / m
    rmse = math.sqrt(sum(d * d for d in diffs) / m)

    if m >= 2:
        sd_diff = math.sqrt(sum((d - bias) ** 2 for d in diffs) / (m - 1))
        loa_lower = bias - 1.96 * sd_diff
        loa_upper = bias + 1.96 * sd_diff
    else:
        sd_diff = None
        loa_lower = None
        loa_upper = None

    return ContinuousValidationResult(
        metric=metric,
        unit=unit,
        n_total=n_total,
        n_good_paired=m,
        exclusion_rate_pct=round(exclusion_rate_pct, 3),
        bias=round(bias, 4),
        mae=round(mae, 4),
        rmse=round(rmse, 4),
        sd_diff=round(sd_diff, 4) if sd_diff is not None else None,
        loa_lower_95=round(loa_lower, 4) if loa_lower is not None else None,
        loa_upper_95=round(loa_upper, 4) if loa_upper is not None else None,
    )


def evaluate_activity(
    ref_labels: Sequence[str],
    hw2_labels: Sequence[str],
    classes: Sequence[str] = ACTIVITY_CLASSES,
) -> ActivityValidationResult:
    if len(ref_labels) != len(hw2_labels):
        raise ValueError("ref_labels and hw2_labels must have identical length")

    cls_tuple = tuple(classes)
    matrix: dict[str, dict[str, int]] = {r: {p: 0 for p in cls_tuple} for r in cls_tuple}
    n = 0
    correct = 0
    for r, p in zip(ref_labels, hw2_labels):
        r_u, p_u = r.strip().upper(), p.strip().upper()
        if r_u in matrix and p_u in matrix[r_u]:
            matrix[r_u][p_u] += 1
            n += 1
            if r_u == p_u:
                correct += 1

    if n == 0:
        return ActivityValidationResult(cls_tuple, 0, None, None, None, matrix)

    accuracy = correct / n
    f1s: list[float] = []
    pe = 0.0
    for c in cls_tuple:
        tp = matrix[c][c]
        row_sum = sum(matrix[c][p] for p in cls_tuple)
        col_sum = sum(matrix[r][c] for r in cls_tuple)
        pe += (row_sum / n) * (col_sum / n)
        if row_sum > 0 or col_sum > 0:
            denom = 2 * tp + (col_sum - tp) + (row_sum - tp)
            f1s.append((2 * tp / denom) if denom > 0 else 0.0)

    macro_f1 = sum(f1s) / len(f1s) if f1s else 0.0
    kappa = 1.0 if math.isclose(1.0 - pe, 0.0) else (accuracy - pe) / (1.0 - pe)

    return ActivityValidationResult(
        classes=cls_tuple,
        n_paired=n,
        accuracy=round(accuracy, 4),
        macro_f1=round(macro_f1, 4),
        cohens_kappa=round(kappa, 4),
        confusion_matrix=matrix,
    )


def _opt_float(val: str | None) -> float | None:
    if val is None or val.strip() == "":
        return None
    return float(val)


def evaluate_csv(csv_path: Path) -> dict:
    ref_hr, hw2_hr, hr_q = [], [], []
    ref_spo2, hw2_spo2, spo2_q = [], [], []
    ref_temp, hw2_temp, temp_q = [], [], []
    ref_act, hw2_act = [], []

    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            ref_hr.append(_opt_float(row.get("ref_hr")))
            hw2_hr.append(_opt_float(row.get("hw2_hr")))
            hr_q.append((row.get("hw2_hr_q") or "INVALID").strip().upper())

            ref_spo2.append(_opt_float(row.get("ref_spo2")))
            hw2_spo2.append(_opt_float(row.get("hw2_spo2")))
            spo2_q.append((row.get("hw2_spo2_q") or "INVALID").strip().upper())

            ref_temp.append(_opt_float(row.get("ref_temp")))
            hw2_temp.append(_opt_float(row.get("hw2_temp")))
            temp_q.append((row.get("hw2_temp_q") or "INVALID").strip().upper())

            if row.get("ref_activity") and row.get("hw2_activity"):
                ref_act.append(row["ref_activity"])
                hw2_act.append(row["hw2_activity"])

    return {
        "source_csv": str(csv_path),
        "hr": asdict(evaluate_continuous("hr", "bpm", ref_hr, hw2_hr, hr_q)),
        "spo2": asdict(evaluate_continuous("spo2", "%", ref_spo2, hw2_spo2, spo2_q)),
        "skin_temp": asdict(evaluate_continuous("skin_temp", "degC", ref_temp, hw2_temp, temp_q)),
        "activity": asdict(evaluate_activity(ref_act, hw2_act)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate HW-2 paired reference-device CSV recordings.")
    parser.add_argument("--csv", type=Path, required=True, help="Input paired benchmark CSV")
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output report path")
    args = parser.parse_args()

    summary = evaluate_csv(args.csv)
    rendered = json.dumps(summary, indent=2)
    print(rendered)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
