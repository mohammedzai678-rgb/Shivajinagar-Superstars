"""Reference Python implementation of the HW-2 Real-Time Alert Engine.

Matches ``protocol/ALERT_ENGINE_SPEC.md`` v1 with bit-for-bit tick semantics
shared with the ESP32 C++ firmware in ``firmware/lib/hw2_core/``.

Clinical status: every numeric parameter here is a configurable engineering
default for a research prototype, NOT a clinically validated diagnostic threshold.
"""
from __future__ import annotations

import copy
import secrets
from dataclasses import dataclass, field
from typing import Any, Literal

MetricName = Literal["hr", "spo2", "temp"]
METRICS_ORDER: tuple[MetricName, ...] = ("hr", "spo2", "temp")

LEVEL_RANK: dict[str, int] = {
    "GREEN": 0,
    "AMBER": 1,
    "RED": 2,
}


def max_level(a: str, b: str) -> str:
    return a if LEVEL_RANK.get(a, 0) >= LEVEL_RANK.get(b, 0) else b


def activity_to_group(activity: str | None) -> str:
    act = (activity or "UNKNOWN").upper()
    if act == "REST":
        return "rest"
    if act == "LIGHT":
        return "light"
    if act in ("MODERATE", "VIGOROUS"):
        return "active"
    return "rest"


DEFAULT_SAFETY_NET: dict[str, dict[str, float]] = {
    "hr": {"red_low": 40.0, "red_high": 180.0, "amber_low": 45.0, "amber_high": 150.0},
    "spo2": {"red_low": 88.0, "amber_low": 92.0},
    "temp": {"amber_high": 37.5, "red_high": 39.0},
}


@dataclass(frozen=True)
class MetricParams:
    direction: Literal["two-sided", "low-only"]
    scale_floor: float
    z_amber: float = 3.0
    z_red: float = 5.0
    hyst: float = 0.5
    T_amber: float = 60.0
    T_red: float = 20.0
    T_escalate: float = 600.0
    T_clear: float = 60.0
    T_stale: float = 10.0
    T_unrel_reset: float = 30.0
    T_degraded: float = 120.0


DEFAULT_METRIC_PARAMS: dict[MetricName, MetricParams] = {
    "hr": MetricParams(
        direction="two-sided",
        scale_floor=3.0,
        T_amber=60.0,
        T_red=20.0,
        T_escalate=600.0,
        T_clear=60.0,
        T_stale=10.0,
        T_unrel_reset=30.0,
        T_degraded=120.0,
    ),
    "spo2": MetricParams(
        direction="low-only",
        scale_floor=1.0,
        T_amber=60.0,
        T_red=20.0,
        T_escalate=600.0,
        T_clear=60.0,
        T_stale=10.0,
        T_unrel_reset=30.0,
        T_degraded=120.0,
    ),
    "temp": MetricParams(
        direction="two-sided",
        scale_floor=0.20,
        T_amber=120.0,
        T_red=60.0,
        T_escalate=1800.0,
        T_clear=120.0,
        T_stale=30.0,
        T_unrel_reset=60.0,
        T_degraded=300.0,
    ),
}


@dataclass
class MetricSample:
    v: float | None
    q: str = "GOOD"


@dataclass
class AlertTransitionEvent:
    t: int
    alert_id: str
    metric: str                  # "hr" | "spo2" | "temp" | "system"
    kind: str                    # "raised" | "escalated" | "deescalated" | "resolved"
    level: str                   # "GREEN" | "AMBER" | "RED"
    previous_level: str
    rule: str
    reason: str
    value: float | None = None
    z: float | None = None
    activity: str = "REST"
    quality: str = "GOOD"
    baseline: dict[str, Any] | None = None


@dataclass
class MetricRuntimeState:
    level: str = "GREEN"
    held_level: str = "GREEN"
    output_state: str = "GREEN"
    unrel_reason: str | None = None
    t_last_valid: float | None = None
    unrel_time: float = 0.0
    amber_t: float = 0.0
    red_t: float = 0.0
    in_amber_t: float = 0.0
    clear_t: float = 0.0
    degraded_raised: bool = False
    degraded_alert_id: str | None = None
    episode_id: str | None = None
    episode_rule: str = "baseline_deviation"
    last_z: float | None = None


@dataclass
class TickResult:
    t: int
    states: dict[MetricName, str]
    held_levels: dict[MetricName, str]
    z_scores: dict[MetricName, float | None]
    overall: str
    events: list[AlertTransitionEvent] = field(default_factory=list)


class AlertEngine:
    """Stateful 1-Hz physiological & signal-quality alert engine."""

    def __init__(
        self,
        device_id: str = "HW2-000000000000",
        monitoring: bool = True,
        baseline: dict[str, Any] | None = None,
        safety_net: dict[str, dict[str, float]] | None = None,
        metric_params: dict[MetricName, MetricParams] | None = None,
    ) -> None:
        self.device_id = device_id
        self.monitoring = monitoring
        self.baseline: dict[str, Any] = copy.deepcopy(baseline) if baseline else {}
        self.safety_net: dict[str, dict[str, float]] = copy.deepcopy(DEFAULT_SAFETY_NET)
        if safety_net:
            for m, cfg in safety_net.items():
                if cfg is not None:
                    self.safety_net[m] = copy.deepcopy(cfg)
        self.params: dict[MetricName, MetricParams] = (
            copy.deepcopy(metric_params) if metric_params else copy.deepcopy(DEFAULT_METRIC_PARAMS)
        )
        self.state: dict[MetricName, MetricRuntimeState] = {
            m: MetricRuntimeState() for m in METRICS_ORDER
        }
        self._prev_cand: dict[MetricName, str] = {m: "GREEN" for m in METRICS_ORDER}
        self._tick_index: int = 0

    def update_baseline(self, baseline: dict[str, Any] | None) -> None:
        self.baseline = copy.deepcopy(baseline) if baseline else {}

    def _new_alert_id(self, t: int, metric: str) -> str:
        suffix = secrets.token_hex(2)
        return f"ALR-{self.device_id}-T{t:06d}-{metric}-{suffix}"

    def _safety_net_level(self, metric: MetricName, x: float) -> str:
        limits = self.safety_net.get(metric, {})
        red_low = limits.get("red_low")
        red_high = limits.get("red_high")
        amber_low = limits.get("amber_low")
        amber_high = limits.get("amber_high")

        if (red_low is not None and x < red_low) or (red_high is not None and x > red_high):
            return "RED"
        if (amber_low is not None and x < amber_low) or (amber_high is not None and x > amber_high):
            return "AMBER"
        return "GREEN"

    def _lookup_baseline(self, metric: MetricName, activity: str) -> tuple[dict[str, Any] | None, str]:
        group = activity_to_group(activity)
        # Support either {"hr": {"rest": {...}}} or {"metrics": {"hr": {"rest": {...}}}}
        metrics_root = self.baseline.get("metrics", self.baseline) if self.baseline else {}
        m_dict = metrics_root.get(metric) if isinstance(metrics_root, dict) else None
        if not isinstance(m_dict, dict):
            return None, group
        b = m_dict.get(group)
        if not isinstance(b, dict) or b.get("center") is None or b.get("scale") is None:
            return None, group
        return b, group

    def step(
        self,
        samples: dict[MetricName, MetricSample],
        activity: str = "REST",
        dt: float = 1.0,
        t: int | None = None,
    ) -> TickResult:
        """Advance the engine by one 1-second tick across ``hr, spo2, temp``."""
        tick_t = self._tick_index if t is None else t
        self._tick_index = tick_t + 1

        events: list[AlertTransitionEvent] = []
        curr_cand: dict[MetricName, str] = {m: "GREEN" for m in METRICS_ORDER}

        for m in METRICS_ORDER:
            sample = samples.get(m, MetricSample(v=None, q="STALE"))
            x = sample.v
            q = sample.q or "INVALID"
            p = self.params[m]
            st = self.state[m]

            # Update t_last_valid first if GOOD and value is present (ALERT_ENGINE_SPEC.md §1, §3)
            if x is not None and q == "GOOD":
                st.t_last_valid = float(tick_t)

            reliable = (
                x is not None
                and q == "GOOD"
                and st.t_last_valid is not None
                and (float(tick_t) - st.t_last_valid) <= p.T_stale
            )

            if not reliable:
                st.unrel_time += dt
                st.unrel_reason = "STALE" if q == "GOOD" else q
                st.output_state = "UNRELIABLE"
                st.last_z = None
                curr_cand[m] = "GREEN"
                # held_level stays as level prior to any timer reset
                if st.level != "GREEN":
                    st.held_level = st.level

                if st.unrel_time >= p.T_unrel_reset:
                    st.amber_t = 0.0
                    st.red_t = 0.0
                    st.clear_t = 0.0
                    st.in_amber_t = 0.0
                    if st.level != "GREEN":
                        prev_lvl = st.level
                        ep_id = st.episode_id or self._new_alert_id(tick_t, m)
                        events.append(
                            AlertTransitionEvent(
                                t=tick_t,
                                alert_id=ep_id,
                                metric=m,
                                kind="resolved",
                                level="GREEN",
                                previous_level=prev_lvl,
                                rule=st.episode_rule,
                                reason="reset: signal unreliable",
                                value=x,
                                z=None,
                                activity=activity,
                                quality=st.unrel_reason,
                            )
                        )
                        st.level = "GREEN"
                        st.episode_id = None

                if self.monitoring and st.unrel_time >= p.T_degraded and not st.degraded_raised:
                    st.degraded_raised = True
                    st.degraded_alert_id = self._new_alert_id(tick_t, "system")
                    events.append(
                        AlertTransitionEvent(
                            t=tick_t,
                            alert_id=st.degraded_alert_id,
                            metric="system",
                            kind="raised",
                            level="AMBER",
                            previous_level="GREEN",
                            rule="monitoring_degraded",
                            reason=f"{m.upper()} unreliable ({st.unrel_reason}) for {int(st.unrel_time)} s while monitoring",
                            value=None,
                            z=None,
                            activity=activity,
                            quality=st.unrel_reason,
                        )
                    )
                continue

            # Reliable sample path
            assert x is not None
            st.unrel_time = 0.0
            st.unrel_reason = None
            if st.degraded_raised:
                deg_id = st.degraded_alert_id or self._new_alert_id(tick_t, "system")
                events.append(
                    AlertTransitionEvent(
                        t=tick_t,
                        alert_id=deg_id,
                        metric="system",
                        kind="resolved",
                        level="GREEN",
                        previous_level="AMBER",
                        rule="monitoring_degraded",
                        reason=f"{m.upper()} signal reliability restored",
                        value=x,
                        z=None,
                        activity=activity,
                        quality="GOOD",
                    )
                )
                st.degraded_raised = False
                st.degraded_alert_id = None

            b_entry, group = self._lookup_baseline(m, activity)
            b_snapshot: dict[str, Any] | None = None
            if b_entry is not None:
                s = max(float(b_entry["scale"]), p.scale_floor)
                z = (float(x) - float(b_entry["center"])) / s
                d = abs(z) if p.direction == "two-sided" else max(0.0, -z)
                b_snapshot = {
                    "center": float(b_entry["center"]),
                    "scale": float(b_entry["scale"]),
                    "version": self.baseline.get("version"),
                    "activity_group": group,
                }
            else:
                z = None
                d = 0.0
            st.last_z = z

            net = self._safety_net_level(m, float(x))
            dev_cand = "RED" if d >= p.z_red else ("AMBER" if d >= p.z_amber else "GREEN")
            cand = max_level(net, dev_cand)
            curr_cand[m] = cand
            rule = "safety_net" if (net == cand and net != "GREEN") else "baseline_deviation"

            other_elevated = sum(
                1
                for other_m in METRICS_ORDER
                if other_m != m and LEVEL_RANK[self._prev_cand[other_m]] >= LEVEL_RANK["AMBER"]
            )
            k = 0.5 if (other_elevated >= 1 and LEVEL_RANK[cand] >= LEVEL_RANK["AMBER"]) else 1.0

            st.amber_t = (st.amber_t + dt) if LEVEL_RANK[cand] >= LEVEL_RANK["AMBER"] else 0.0
            st.red_t = (st.red_t + dt) if cand == "RED" else 0.0

            prev_level = st.level
            transition_kind: str | None = None
            transition_rule: str = rule

            if st.level == "GREEN":
                if st.red_t >= p.T_red * k:
                    st.level = "RED"
                    transition_kind = "raised"
                    if k < 1.0 and st.red_t < p.T_red:
                        transition_rule = "multi_sensor"
                elif st.amber_t >= p.T_amber * k:
                    st.level = "AMBER"
                    transition_kind = "raised"
                    if k < 1.0 and st.amber_t < p.T_amber:
                        transition_rule = "multi_sensor"
            elif st.level == "AMBER":
                st.in_amber_t += dt
                if st.red_t >= p.T_red * k:
                    st.level = "RED"
                    transition_kind = "escalated"
                    if k < 1.0 and st.red_t < p.T_red:
                        transition_rule = "multi_sensor"
                elif st.in_amber_t >= p.T_escalate:
                    st.level = "RED"
                    transition_kind = "escalated"
                    transition_rule = "persistent_amber"
                else:
                    exiting = (d < (p.z_amber - p.hyst)) and (LEVEL_RANK[net] < LEVEL_RANK["AMBER"])
                    st.clear_t = (st.clear_t + dt) if exiting else 0.0
                    if st.clear_t >= p.T_clear:
                        st.level = "GREEN"
                        transition_kind = "resolved"
                        transition_rule = st.episode_rule
            elif st.level == "RED":
                exiting = (d < (p.z_red - p.hyst)) and (LEVEL_RANK[net] < LEVEL_RANK["RED"])
                st.clear_t = (st.clear_t + dt) if exiting else 0.0
                if st.clear_t >= p.T_clear:
                    st.level = "AMBER"
                    transition_kind = "deescalated"
                    transition_rule = st.episode_rule

            if st.level != prev_level and transition_kind is not None:
                st.clear_t = 0.0
                if st.level == "AMBER":
                    st.in_amber_t = 0.0

                if prev_level == "GREEN":
                    st.episode_id = self._new_alert_id(tick_t, m)
                    st.episode_rule = transition_rule
                ep_id = st.episode_id or self._new_alert_id(tick_t, m)

                reason = self._format_reason(
                    metric=m,
                    kind=transition_kind,
                    new_level=st.level,
                    rule=transition_rule,
                    x=float(x),
                    z=z,
                    activity=activity,
                )
                events.append(
                    AlertTransitionEvent(
                        t=tick_t,
                        alert_id=ep_id,
                        metric=m,
                        kind=transition_kind,
                        level=st.level,
                        previous_level=prev_level,
                        rule=transition_rule,
                        reason=reason,
                        value=float(x),
                        z=round(z, 3) if z is not None else None,
                        activity=activity,
                        quality="GOOD",
                        baseline=b_snapshot,
                    )
                )
                if st.level == "GREEN":
                    st.episode_id = None

            st.output_state = st.level
            st.held_level = st.level

        self._prev_cand = curr_cand
        overall = self.compute_overall()
        return TickResult(
            t=tick_t,
            states={m: self.state[m].output_state for m in METRICS_ORDER},
            held_levels={m: self.state[m].held_level for m in METRICS_ORDER},
            z_scores={m: self.state[m].last_z for m in METRICS_ORDER},
            overall=overall,
            events=events,
        )

    def compute_overall(self) -> str:
        """ALERT_ENGINE_SPEC.md §4 overall status aggregation."""
        out_states = [self.state[m].output_state for m in METRICS_ORDER]
        any_system_amber = any(self.state[m].degraded_raised for m in METRICS_ORDER)
        if "RED" in out_states:
            return "RED"
        if "AMBER" in out_states or any_system_amber:
            return "AMBER"
        if "UNRELIABLE" in out_states:
            return "UNRELIABLE"
        return "GREEN"

    @staticmethod
    def _format_reason(
        metric: MetricName,
        kind: str,
        new_level: str,
        rule: str,
        x: float,
        z: float | None,
        activity: str,
    ) -> str:
        units = {"hr": "bpm", "spo2": "%", "temp": "C"}
        u = units[metric]
        if kind == "resolved":
            return f"{metric.upper()} returned within normal range ({x:.1f} {u})"
        if kind == "deescalated":
            return f"{metric.upper()} stepped down to {new_level} ({x:.1f} {u})"
        if rule == "persistent_amber":
            return f"{metric.upper()} remained in AMBER continuously and escalated to RED ({x:.1f} {u})"
        if rule == "safety_net":
            return f"{metric.upper()} {x:.1f} {u} crossed {new_level} safety-net threshold"
        if z is not None:
            return f"{metric.upper()} {x:.1f} {u} is {z:+.2f} robust SD from {activity.lower()} baseline ({rule})"
        return f"{metric.upper()} {x:.1f} {u} triggered {new_level} ({rule})"


def run_vector_case(case: dict[str, Any]) -> tuple[dict[int, TickResult], list[AlertTransitionEvent]]:
    """Replay a test-vector case from ``alert_engine_vectors.json`` and return all checkpoints & events."""
    engine = AlertEngine(
        monitoring=bool(case.get("monitoring", True)),
        baseline=case.get("baseline"),
        safety_net=case.get("safety_net"),
    )
    tick_results: dict[int, TickResult] = {}
    all_events: list[AlertTransitionEvent] = []
    t = 0
    for seg in case["segments"]:
        dur = int(seg["duration_s"])
        act = seg.get("activity", "REST")
        for _ in range(dur):
            samples: dict[MetricName, MetricSample] = {}
            for m in METRICS_ORDER:
                m_spec = seg.get(m, {"v": None, "q": "STALE"})
                samples[m] = MetricSample(v=m_spec.get("v"), q=m_spec.get("q", "GOOD"))
            res = engine.step(samples=samples, activity=act, dt=1.0, t=t)
            tick_results[t] = res
            all_events.extend(res.events)
            t += 1
    return tick_results, all_events
