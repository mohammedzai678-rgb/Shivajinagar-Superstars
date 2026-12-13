"""Safe Supervised Offline Contextual Bandit for Non-Medical Astronaut Reminder Scheduling.

STRICT SAFETY CONSTRAINTS (Specification §20 & Rule #10):
1. NEVER modifies physiological alert thresholds (z_amber, z_red, safety-net) or SOS logic.
2. HARD-BLOCKS medical/circadian reminder categories: ``medication``, ``health_check``, ``sleep``.
   Only non-medical habit categories (``hydration``, ``exercise``, ``custom``) are eligible.
3. Bounded action space: delivery offsets restricted to ``{-15, 0, +15, +30}`` minutes.
4. Advisory output ONLY: emits ``requires_human_approval=True`` proposals for Mission Control /
   astronaut confirmation — never silently mutates schedules.
5. Honest research status: evaluated offline via Inverse Propensity Scoring (IPS) replay;
   no unvalidated clinical health-outcome claims are made.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

ALLOWED_RL_CATEGORIES = frozenset({"hydration", "exercise", "custom"})
BLOCKED_MEDICAL_CATEGORIES = frozenset({"medication", "health_check", "sleep", "mission_task"})
ALLOWED_OFFSET_ACTIONS_MIN: tuple[int, ...] = (-15, 0, 15, 30)


class RLSafetyViolationError(PermissionError):
    """Raised whenever an RL call attempts to touch medical reminders, alert thresholds, or SOS."""


@dataclass(frozen=True)
class ReminderContext:
    category: str
    hour_utc: int                   # 0..23
    activity: str                   # REST | LIGHT | MODERATE | VIGOROUS
    recent_completion_rate: float   # 0.0..1.0 over last 10 reminders
    recent_snooze_count: int        # 0..5 in last 6 hours

    def to_feature_vector(self) -> np.ndarray:
        """6-D bounded feature vector [bias, sin(hour), cos(hour), is_active, comp_rate, snooze_norm]."""
        angle = 2.0 * math.pi * (self.hour_utc % 24) / 24.0
        is_active = 1.0 if self.activity.upper() in ("MODERATE", "VIGOROUS") else 0.0
        comp = min(1.0, max(0.0, float(self.recent_completion_rate)))
        snz = min(1.0, max(0.0, float(self.recent_snooze_count) / 5.0))
        return np.array([1.0, math.sin(angle), math.cos(angle), is_active, comp, snz], dtype=np.float64)


@dataclass(frozen=True)
class LoggedBanditInteraction:
    context: ReminderContext
    action_offset_min: int
    outcome: str                    # "completed" | "snoozed" | "dismissed"
    notifications_last_hour: int = 0
    logging_propensity: float = 0.25


@dataclass(frozen=True)
class ScheduleRecommendation:
    category: str
    recommended_offset_min: int
    expected_reward: float
    ucb_score: float
    requires_human_approval: bool = True
    safety_verified: bool = True
    note: str = "Advisory proposal only — requires astronaut or Mission Control approval."


def compute_reminder_reward(outcome: str, notifications_last_hour: int = 0) -> float:
    """Reward function penalizing notification fatigue while rewarding timely completion."""
    o = outcome.strip().lower()
    base = 1.0 if o == "completed" else (0.0 if o == "snoozed" else -0.5)
    fatigue_penalty = 0.10 * max(0, notifications_last_hour - 1)
    return round(base - fatigue_penalty, 4)


def enforce_rl_safety_constraints(category: str, target_subsystem: str = "reminder_timing") -> None:
    if target_subsystem != "reminder_timing":
        raise RLSafetyViolationError(
            f"RL agent is strictly forbidden from modifying '{target_subsystem}' (thresholds and SOS are immutable)."
        )
    cat = category.strip().lower()
    if cat in BLOCKED_MEDICAL_CATEGORIES or cat not in ALLOWED_RL_CATEGORIES:
        raise RLSafetyViolationError(
            f"Reminder category '{category}' is blocked from RL scheduling; "
            f"only {sorted(ALLOWED_RL_CATEGORIES)} are permitted."
        )


class SafeLinUCBReminderBandit:
    """Disjoint Ridge-Regression LinUCB contextual bandit with hard safety guardrails."""

    def __init__(self, alpha: float = 0.6, l2_reg: float = 1.0) -> None:
        self.alpha = float(alpha)
        self.l2_reg = float(l2_reg)
        self.dim = 6
        self.actions = ALLOWED_OFFSET_ACTIONS_MIN
        self._A: dict[int, np.ndarray] = {
            a: np.eye(self.dim, dtype=np.float64) * self.l2_reg for a in self.actions
        }
        self._b: dict[int, np.ndarray] = {
            a: np.zeros(self.dim, dtype=np.float64) for a in self.actions
        }
        self.n_updates = 0

    def fit_offline(self, logs: Sequence[LoggedBanditInteraction]) -> int:
        used = 0
        for row in logs:
            enforce_rl_safety_constraints(row.context.category)
            if row.action_offset_min not in self.actions:
                raise RLSafetyViolationError(f"Out-of-bounds offset action: {row.action_offset_min}")
            x = row.context.to_feature_vector()
            r = compute_reminder_reward(row.outcome, row.notifications_last_hour)
            self._A[row.action_offset_min] += np.outer(x, x)
            self._b[row.action_offset_min] += r * x
            self.n_updates += 1
            used += 1
        return used

    def recommend(self, context: ReminderContext, explore: bool = False) -> ScheduleRecommendation:
        enforce_rl_safety_constraints(context.category)
        x = context.to_feature_vector()

        best_a = 0
        best_score = -1e9
        best_mean = 0.0

        for a in self.actions:
            A_inv = np.linalg.inv(self._A[a])
            theta = A_inv @ self._b[a]
            mean_r = float(theta @ x)
            bonus = self.alpha * math.sqrt(max(0.0, float(x @ A_inv @ x))) if explore else 0.0
            score = mean_r + bonus
            if score > best_score:
                best_score = score
                best_mean = mean_r
                best_a = a

        return ScheduleRecommendation(
            category=context.category,
            recommended_offset_min=best_a,
            expected_reward=round(best_mean, 4),
            ucb_score=round(best_score, 4),
            requires_human_approval=True,
            safety_verified=True,
        )


def evaluate_ips_offline(
    bandit: SafeLinUCBReminderBandit,
    eval_logs: Sequence[LoggedBanditInteraction],
) -> dict[str, float]:
    """Offline Inverse Propensity Scoring (IPS) evaluation vs fixed 0-minute schedule."""
    if not eval_logs:
        return {"n_eval": 0, "ips_bandit_reward": 0.0, "ips_fixed_zero_reward": 0.0}

    bandit_acc = 0.0
    bandit_w = 0.0
    fixed_acc = 0.0
    fixed_w = 0.0

    for item in eval_logs:
        enforce_rl_safety_constraints(item.context.category)
        p = max(0.05, float(item.logging_propensity))
        r = compute_reminder_reward(item.outcome, item.notifications_last_hour)
        rec = bandit.recommend(item.context, explore=False)
        if rec.recommended_offset_min == item.action_offset_min:
            w = 1.0 / p
            bandit_acc += w * r
            bandit_w += w
        if item.action_offset_min == 0:
            w = 1.0 / p
            fixed_acc += w * r
            fixed_w += w

    return {
        "n_eval": float(len(eval_logs)),
        "ips_bandit_reward": round(bandit_acc / bandit_w, 4) if bandit_w > 0 else 0.0,
        "ips_fixed_zero_reward": round(fixed_acc / fixed_w, 4) if fixed_w > 0 else 0.0,
    }


def generate_synthetic_experiment_logs(n: int = 240, seed: int = 7) -> list[LoggedBanditInteraction]:
    """Generate clearly-labelled synthetic reminder interaction logs for offline sandbox evaluation."""
    rng = np.random.default_rng(seed)
    categories = ("hydration", "exercise", "custom")
    activities = ("REST", "LIGHT", "MODERATE", "VIGOROUS")
    logs: list[LoggedBanditInteraction] = []

    for _ in range(n):
        cat = str(categories[int(rng.integers(0, len(categories)))])
        act = str(activities[int(rng.integers(0, len(activities)))])
        hour = int(rng.integers(6, 22))
        comp_rate = float(rng.uniform(0.4, 0.95))
        snz = int(rng.integers(0, 4))
        action = int(ALLOWED_OFFSET_ACTIONS_MIN[int(rng.integers(0, len(ALLOWED_OFFSET_ACTIONS_MIN)))])
        notif_load = int(rng.integers(0, 3))

        # Synthetic user preference: during MODERATE/VIGOROUS activity, deferring +15/+30m yields higher completion
        busy = act in ("MODERATE", "VIGOROUS")
        p_complete = 0.78 if (busy and action >= 15) or (not busy and action == 0) else 0.38
        draw = float(rng.random())
        outcome = "completed" if draw < p_complete else ("snoozed" if draw < p_complete + 0.35 else "dismissed")

        logs.append(
            LoggedBanditInteraction(
                context=ReminderContext(
                    category=cat,
                    hour_utc=hour,
                    activity=act,
                    recent_completion_rate=comp_rate,
                    recent_snooze_count=snz,
                ),
                action_offset_min=action,
                outcome=outcome,
                notifications_last_hour=notif_load,
                logging_propensity=0.25,
            )
        )
    return logs
