"""Unit tests for the HW-2 Bland-Altman & activity accuracy evaluation utility."""
from pathlib import Path
import pytest

from tests.validation.evaluate_accuracy import evaluate_activity, evaluate_continuous, evaluate_csv


def test_continuous_bland_altman_and_quality_exclusion():
    ref = [70.0, 72.0, 74.0, 76.0, 78.0]
    hw2 = [71.0, 71.0, 76.0, 140.0, None]
    qual = ["GOOD", "GOOD", "GOOD", "MOTION", "NO_CONTACT"]

    res = evaluate_continuous("hr", "bpm", ref, hw2, qual)
    assert res.n_total == 5
    assert res.n_good_paired == 3
    # 2 of 5 samples excluded by signal quality -> 40.0% exclusion rate
    assert res.exclusion_rate_pct == pytest.approx(40.0)
    # Differences for GOOD samples: +1, -1, +2 -> bias = 2/3, MAE = 4/3, RMSE = sqrt(6/3) = sqrt(2)
    assert res.bias == pytest.approx(2.0 / 3.0, abs=1e-3)
    assert res.mae == pytest.approx(4.0 / 3.0, abs=1e-3)
    assert res.rmse == pytest.approx(2.0 ** 0.5, abs=1e-3)
    assert res.loa_lower_95 is not None and res.loa_upper_95 is not None
    assert res.loa_lower_95 < res.bias < res.loa_upper_95


def test_activity_confusion_and_kappa():
    ref = ["REST", "REST", "LIGHT", "MODERATE", "VIGOROUS", "VIGOROUS"]
    hw2 = ["REST", "REST", "LIGHT", "LIGHT", "VIGOROUS", "VIGOROUS"]

    res = evaluate_activity(ref, hw2)
    assert res.n_paired == 6
    assert res.accuracy == pytest.approx(5 / 6, abs=1e-3)
    assert res.cohens_kappa is not None and res.cohens_kappa > 0.7
    assert res.confusion_matrix["MODERATE"]["LIGHT"] == 1


def test_csv_roundtrip(tmp_path: Path):
    csv_file = tmp_path / "paired.csv"
    csv_file.write_text(
        "ts,ref_hr,hw2_hr,hw2_hr_q,ref_spo2,hw2_spo2,hw2_spo2_q,ref_temp,hw2_temp,hw2_temp_q,ref_activity,hw2_activity\n"
        "1,68,69,GOOD,98,97,GOOD,33.2,33.3,GOOD,REST,REST\n"
        "2,69,70,GOOD,98,98,GOOD,33.2,33.2,GOOD,REST,REST\n"
        "3,70,125,MOTION,98,84,MOTION,33.3,33.3,GOOD,LIGHT,LIGHT\n",
        encoding="utf-8",
    )
    out = evaluate_csv(csv_file)
    assert out["hr"]["n_good_paired"] == 2
    assert out["hr"]["exclusion_rate_pct"] == pytest.approx(33.333, abs=1e-2)
    assert out["skin_temp"]["n_good_paired"] == 3
    assert out["activity"]["accuracy"] == 1.0
