"""Generate and verify ``protocol/test_vectors/alert_engine_vectors.json``.

Usage (from repo root):
    python -m backend.app.alerts.generate_vectors
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.app.alerts.engine import run_vector_case

STANDARD_BASELINE: dict[str, Any] = {
    "hr": {
        "rest": {"center": 64.0, "scale": 4.0, "n": 500},
        "light": {"center": 82.0, "scale": 6.0, "n": 200},
        "active": None,
    },
    "spo2": {
        "rest": {"center": 97.5, "scale": 0.8, "n": 500},
    },
    "temp": {
        "rest": {"center": 33.5, "scale": 0.3, "n": 500},
    },
}


def _seg(
    duration_s: int,
    hr: tuple[float | None, str] = (66.0, "GOOD"),
    spo2: tuple[float | None, str] = (97.5, "GOOD"),
    temp: tuple[float | None, str] = (33.5, "GOOD"),
    activity: str = "REST",
) -> dict[str, Any]:
    return {
        "duration_s": duration_s,
        "activity": activity,
        "hr": {"v": hr[0], "q": hr[1]},
        "spo2": {"v": spo2[0], "q": spo2[1]},
        "temp": {"v": temp[0], "q": temp[1]},
    }


def build_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = [
        # 1. Sustained AMBER baseline deviation on HR (60 s persistence)
        {
            "name": "hr_sustained_amber",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                _seg(120, hr=(66.0, "GOOD")),
                # z = (78 - 64) / 4 = 3.5 >= 3.0 -> AMBER after 60 ticks (t=120..179)
                _seg(65, hr=(78.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 119, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 178, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 179, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
            ],
            "events": [
                {"t": 179, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"}
            ],
        },
        # 2. Rapid RED baseline deviation on HR (20 s persistence)
        {
            "name": "hr_sustained_red",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                _seg(30, hr=(64.0, "GOOD")),
                # z = (88 - 64) / 4 = 6.0 >= 5.0 -> RED after 20 ticks (t=30..49)
                _seg(25, hr=(88.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 48, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 49, "states": {"hr": "RED", "spo2": "GREEN", "temp": "GREEN"}, "overall": "RED"},
            ],
            "events": [
                {"t": 49, "metric": "hr", "kind": "raised", "level": "RED", "rule": "baseline_deviation"}
            ],
        },
        # 3. Safety-net triggers without any personal baseline (learning phase)
        {
            "name": "safety_net_without_baseline",
            "monitoring": True,
            "baseline": None,
            "segments": [
                _seg(10, hr=(75.0, "GOOD"), spo2=(97.0, "GOOD"), temp=(33.5, "GOOD")),
                # HR 155 > 150 amber_high for 60 s (t=10..69) -> AMBER at t=69
                _seg(60, hr=(155.0, "GOOD"), spo2=(97.0, "GOOD"), temp=(33.5, "GOOD")),
                # HR 186 > 180 red_high for 20 s (t=70..89) -> RED at t=89
                _seg(25, hr=(186.0, "GOOD"), spo2=(97.0, "GOOD"), temp=(33.5, "GOOD")),
            ],
            "checkpoints": [
                {"t": 68, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 69, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 89, "states": {"hr": "RED", "spo2": "GREEN", "temp": "GREEN"}, "overall": "RED"},
            ],
            "events": [
                {"t": 69, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "safety_net"},
                {"t": 89, "metric": "hr", "kind": "escalated", "level": "RED", "rule": "safety_net"},
            ],
        },
        # 4. Hysteresis prevents premature exit from AMBER until d < z_amber - 0.5 (= 2.5) for 60 s
        {
            "name": "amber_hysteresis_hold_and_clear",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # Enter AMBER at t=59 (z = 3.5)
                _seg(60, hr=(78.0, "GOOD")),
                # z = (75 - 64) / 4 = 2.75 (in [2.5, 3.0) hysteresis band) for 70 s (t=60..129): MUST NOT clear
                _seg(70, hr=(75.0, "GOOD")),
                # z = (72 - 64) / 4 = 2.0 < 2.5 for 60 s (t=130..189): resolves at t=189
                _seg(65, hr=(72.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 59, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 129, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 188, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 189, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
            ],
            "events": [
                {"t": 59, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"},
                {"t": 189, "metric": "hr", "kind": "resolved", "level": "GREEN"},
            ],
        },
        # 5. Brief UNRELIABLE (< 30 s) preserves active AMBER episode; >= 30 s resets & closes episode
        {
            "name": "unreliable_brief_hold_then_reset",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # Enter AMBER at t=59
                _seg(60, hr=(78.0, "GOOD")),
                # 15 s NO_CONTACT (t=60..74) < T_unrel_reset (30 s): UNRELIABLE output, episode stays open
                _seg(15, hr=(None, "NO_CONTACT")),
                # 5 s GOOD elevated HR (t=75..79): immediately resumes AMBER without new raised event
                _seg(5, hr=(78.0, "GOOD")),
                # 35 s NO_CONTACT (t=80..114): at t=109 (30th tick), timer resets & resolves episode
                _seg(35, hr=(None, "NO_CONTACT")),
                # Normal HR (t=115..124): GREEN
                _seg(10, hr=(65.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 70, "states": {"hr": "UNRELIABLE", "spo2": "GREEN", "temp": "GREEN"}, "overall": "UNRELIABLE"},
                {"t": 76, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 110, "states": {"hr": "UNRELIABLE", "spo2": "GREEN", "temp": "GREEN"}, "overall": "UNRELIABLE"},
                {"t": 116, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
            ],
            "events": [
                {"t": 59, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"},
                {"t": 109, "metric": "hr", "kind": "resolved", "level": "GREEN"},
            ],
        },
        # 6. STALE samples reset accumulating AMBER persistence timer after T_unrel_reset (30 s)
        {
            "name": "stale_sample_timer_reset",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # 40 s of AMBER candidate (t=0..39) -> amber_t = 40 (< 60)
                _seg(40, hr=(78.0, "GOOD")),
                # 30 s of STALE (v=null, q=GOOD -> STALE) (t=40..69) -> resets amber_t to 0 at t=69
                _seg(30, hr=(None, "GOOD")),
                # Re-accumulate 60 s from scratch (t=70..129) -> fires at t=129 (NOT t=89)
                _seg(65, hr=(78.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 50, "states": {"hr": "UNRELIABLE", "spo2": "GREEN", "temp": "GREEN"}, "overall": "UNRELIABLE"},
                {"t": 95, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 129, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
            ],
            "events": [
                {"t": 129, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"}
            ],
        },
        # 7. Continuous unreliability >= 120 s while monitoring raises monitoring_degraded system AMBER alert
        {
            "name": "monitoring_degraded_and_recovery",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # SpO2 DISCONNECTED for 125 s (t=0..124): raises monitoring_degraded at t=119
                _seg(125, spo2=(None, "DISCONNECTED")),
                # SpO2 recovers at t=125: resolves monitoring_degraded immediately at t=125
                _seg(10, spo2=(97.5, "GOOD")),
            ],
            "checkpoints": [
                {"t": 118, "states": {"hr": "GREEN", "spo2": "UNRELIABLE", "temp": "GREEN"}, "overall": "UNRELIABLE"},
                {"t": 119, "states": {"hr": "GREEN", "spo2": "UNRELIABLE", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 125, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
            ],
            "events": [
                {"t": 119, "metric": "system", "kind": "raised", "level": "AMBER", "rule": "monitoring_degraded"},
                {"t": 125, "metric": "system", "kind": "resolved", "level": "GREEN", "rule": "monitoring_degraded"},
            ],
        },
        # 8. Multi-sensor agreement halves persistence window (60 s -> 30 s) order-independently
        {
            "name": "multi_sensor_persistence_halving",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                _seg(10),
                # Both HR (z = 3.5) and SpO2 (94.0 -> z = -3.5 using scale_floor=1.0) deviate at t=10..44
                # Fires after 30 ticks at t=39 for BOTH metrics
                _seg(35, hr=(78.0, "GOOD"), spo2=(94.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 38, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 39, "states": {"hr": "AMBER", "spo2": "AMBER", "temp": "GREEN"}, "overall": "AMBER"},
            ],
            "events": [
                {"t": 39, "metric": "hr", "kind": "raised", "level": "AMBER"},
                {"t": 39, "metric": "spo2", "kind": "raised", "level": "AMBER"},
            ],
        },
        # 9. Persistent AMBER escalates to RED after T_escalate (600 s) without crossing z_red
        {
            "name": "persistent_amber_escalation",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # HR z = 3.5: enters AMBER at t=59; 600 ticks in AMBER (t=60..659) -> escalates RED at t=659
                _seg(665, hr=(78.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 59, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 658, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 659, "states": {"hr": "RED", "spo2": "GREEN", "temp": "GREEN"}, "overall": "RED"},
            ],
            "events": [
                {"t": 59, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"},
                {"t": 659, "metric": "hr", "kind": "escalated", "level": "RED", "rule": "persistent_amber"},
            ],
        },
        # 10. Stepwise de-escalation RED -> AMBER -> GREEN (never skips AMBER)
        {
            "name": "red_to_amber_deescalation_to_green",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # HR z = 6.0 for 20 s (t=0..19) -> RED at t=19
                _seg(20, hr=(88.0, "GOOD")),
                # HR z = 0.0 for 60 s (t=20..79) -> steps down ONE level RED -> AMBER at t=79
                # then another 60 s (t=80..139) -> steps down AMBER -> GREEN at t=139
                _seg(125, hr=(64.0, "GOOD")),
            ],
            "checkpoints": [
                {"t": 19, "states": {"hr": "RED", "spo2": "GREEN", "temp": "GREEN"}, "overall": "RED"},
                {"t": 78, "states": {"hr": "RED", "spo2": "GREEN", "temp": "GREEN"}, "overall": "RED"},
                {"t": 79, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 138, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
                {"t": 139, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
            ],
            "events": [
                {"t": 19, "metric": "hr", "kind": "raised", "level": "RED", "rule": "baseline_deviation"},
                {"t": 79, "metric": "hr", "kind": "deescalated", "level": "AMBER"},
                {"t": 139, "metric": "hr", "kind": "resolved", "level": "GREEN"},
            ],
        },
        # 11. SpO2 low-only directionality + scale_floor (1.0 %): positive z never triggers, negative z triggers
        {
            "name": "spo2_low_only_direction",
            "monitoring": True,
            "baseline": {
                "hr": {"rest": {"center": 64.0, "scale": 4.0, "n": 500}},
                "spo2": {"rest": {"center": 96.0, "scale": 0.5, "n": 500}},
                "temp": {"rest": {"center": 33.5, "scale": 0.3, "n": 500}},
            },
            "segments": [
                # SpO2 = 99.8 -> z = +3.8 (above center): low-only d = 0 -> stays GREEN for 80 s (t=0..79)
                _seg(80, spo2=(99.8, "GOOD")),
                # SpO2 = 92.5 -> z = -3.5 (scale_floor=1.0; above 92% safety net so baseline_deviation)
                # 60 s (t=80..139) -> raises AMBER at t=139
                _seg(65, spo2=(92.5, "GOOD")),
            ],
            "checkpoints": [
                {"t": 79, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 138, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 139, "states": {"hr": "GREEN", "spo2": "AMBER", "temp": "GREEN"}, "overall": "AMBER"},
            ],
            "events": [
                {"t": 139, "metric": "spo2", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"}
            ],
        },
        # 12. Missing activity-group baseline (active=null): vigorous exercise uses only safety-net
        {
            "name": "missing_activity_group_baseline",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                # VIGOROUS -> group "active" (null in STANDARD_BASELINE). HR 138 bpm <= 150 safety net -> GREEN
                _seg(100, hr=(138.0, "GOOD"), activity="VIGOROUS"),
                # HR 156 bpm > 150 safety net for 60 s (t=100..159) -> AMBER safety_net at t=159
                _seg(65, hr=(156.0, "GOOD"), activity="VIGOROUS"),
            ],
            "checkpoints": [
                {"t": 99, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 159, "states": {"hr": "AMBER", "spo2": "GREEN", "temp": "GREEN"}, "overall": "AMBER"},
            ],
            "events": [
                {"t": 159, "metric": "hr", "kind": "raised", "level": "AMBER", "rule": "safety_net"}
            ],
        },
        # 13. Motion artefact gating: high HR value marked q=MOTION is gated as UNRELIABLE and never false-alerts
        {
            "name": "motion_artefact_gating",
            "monitoring": True,
            "baseline": STANDARD_BASELINE,
            "segments": [
                _seg(20, hr=(66.0, "GOOD")),
                # 90 s of HR=175 with q="MOTION" (< T_degraded=120 s): must NOT raise HR alert
                _seg(90, hr=(175.0, "MOTION"), activity="MODERATE"),
                _seg(20, hr=(68.0, "GOOD"), activity="REST"),
            ],
            "checkpoints": [
                {"t": 60, "states": {"hr": "UNRELIABLE", "spo2": "GREEN", "temp": "GREEN"}, "overall": "UNRELIABLE"},
                {"t": 120, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
            ],
            "events": [],
        },
        # 14. Skin temperature uses longer persistence window (T_amber = 120 s) and scale_floor = 0.20 C
        {
            "name": "temp_longer_persistence_and_scale_floor",
            "monitoring": True,
            "baseline": {
                "hr": {"rest": {"center": 64.0, "scale": 4.0, "n": 500}},
                "spo2": {"rest": {"center": 97.5, "scale": 0.8, "n": 500}},
                "temp": {"rest": {"center": 33.5, "scale": 0.08, "n": 500}},
            },
            "segments": [
                # scale_floor = 0.20 applies; temp = 34.2 -> z = (34.2 - 33.5) / 0.20 = 3.5 >= 3.0
                # Requires 120 ticks (t=0..119) -> GREEN at t=89 and t=118, AMBER at t=119
                _seg(125, temp=(34.2, "GOOD")),
            ],
            "checkpoints": [
                {"t": 89, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 118, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "GREEN"}, "overall": "GREEN"},
                {"t": 119, "states": {"hr": "GREEN", "spo2": "GREEN", "temp": "AMBER"}, "overall": "AMBER"},
            ],
            "events": [
                {"t": 119, "metric": "temp", "kind": "raised", "level": "AMBER", "rule": "baseline_deviation"}
            ],
        },
    ]
    return cases


def verify_cases(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        name = case["name"]
        ticks, events = run_vector_case(case)

        for cp in case["checkpoints"]:
            t = cp["t"]
            assert t in ticks, f"[{name}] missing checkpoint tick t={t}"
            res = ticks[t]
            assert res.states == cp["states"], (
                f"[{name}] t={t} states mismatch: got {res.states}, expected {cp['states']}"
            )
            assert res.overall == cp["overall"], (
                f"[{name}] t={t} overall mismatch: got {res.overall}, expected {cp['overall']}"
            )

        expected_events = case["events"]
        assert len(events) == len(expected_events), (
            f"[{name}] event count mismatch: got {len(events)} ({events}), expected {len(expected_events)}"
        )
        for got, exp in zip(events, expected_events):
            assert got.t == exp["t"], f"[{name}] event t mismatch: got {got.t}, expected {exp['t']}"
            assert got.metric == exp["metric"], (
                f"[{name}] event metric mismatch at t={got.t}: got {got.metric}, expected {exp['metric']}"
            )
            assert got.kind == exp["kind"], (
                f"[{name}] event kind mismatch at t={got.t}: got {got.kind}, expected {exp['kind']}"
            )
            assert got.level == exp["level"], (
                f"[{name}] event level mismatch at t={got.t}: got {got.level}, expected {exp['level']}"
            )
            if "rule" in exp:
                assert got.rule == exp["rule"], (
                    f"[{name}] event rule mismatch at t={got.t}: got {got.rule}, expected {exp['rule']}"
                )


def generate_vectors_file(output_path: Path | None = None) -> Path:
    repo_root = Path(__file__).resolve().parents[3]
    target = output_path or (repo_root / "protocol" / "test_vectors" / "alert_engine_vectors.json")
    target.parent.mkdir(parents=True, exist_ok=True)

    cases = build_cases()
    verify_cases(cases)

    doc = {
        "version": 1,
        "generated_by": "backend/app/alerts/generate_vectors.py",
        "cases": cases,
    }
    target.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    out = generate_vectors_file()
    print(f"Generated and verified {out}")
