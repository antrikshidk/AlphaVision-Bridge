"""
core/alife/goals.py — Lightweight Slowly Evolving Goal / Intention Loop
=======================================================================
Maintains 4 gentle internal companion intentions driven by biochemistry
and circadian rhythm:
  - check_in_on_focus  : quiet attentive check-in after long active focus
  - wind_down_reminder : soft low-energy cue when melatonin/adenosine climb
  - share_curiosity    : playful remark when novelty/curiosity peak
  - give_space         : deliberate silence when stressed, studying, quiet hours, or muted

Biases `speak_threshold` and `tone_hint` smoothly so proactive remarks feel
threaded across hours instead of isolated random comments.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


GOAL_TONE_HINTS: Dict[str, str] = {
    "check_in_on_focus": "grounded, light check-in, attentive without interrupting",
    "wind_down_reminder": "soft, gentle, low-energy, subtly winding down",
    "share_curiosity": "bright, curious, dryly observant, playful",
    "give_space": "quiet, minimal, respectful of focus and privacy",
}

GOAL_SPEAK_BIAS: Dict[str, float] = {
    "check_in_on_focus": -0.03,
    "wind_down_reminder": 0.04,
    "share_curiosity": -0.04,
    "give_space": 0.16,
}


@dataclass(frozen=True)
class GoalOutput:
    """Current winning internal intention and its gentle behavioral biases."""

    active_goal: str
    activation: float
    speak_threshold_bias: float
    tone_hint: str
    suppressed: bool


class GoalEngine:
    """CPU-only EMA intention tracker coupled to biochemistry and circadian state."""

    def __init__(self, initial: Dict[str, float] | None = None):
        self.activations: Dict[str, float] = {
            "check_in_on_focus": 0.25,
            "wind_down_reminder": 0.15,
            "share_curiosity": 0.30,
            "give_space": 0.25,
        }
        if initial:
            for k in self.activations:
                if k in initial:
                    self.activations[k] = _clamp(float(initial[k]), 0.0, 1.0)
        self.studying_streak_sec: float = 0.0

    def step(
        self,
        *,
        dt_sec: float,
        levels: Dict[str, float],
        app_category: str,
        is_quiet_hours: bool,
        privacy_muted: bool,
        novelty: float,
    ) -> GoalOutput:
        dt = max(0.0, float(dt_sec))

        if app_category == "studying":
            self.studying_streak_sec += dt
        else:
            self.studying_streak_sec = max(0.0, self.studying_streak_sec - dt * 0.5)

        # Hard suppression during studying deep-focus streaks, quiet hours, or privacy mute
        suppressed = bool(
            privacy_muted
            or is_quiet_hours
            or self.studying_streak_sec >= 900.0
        )

        # Target drives from biochemistry
        bor = levels.get("boredom", 0.2)
        lon = levels.get("loneliness", 0.2)
        cur = levels.get("curiosity", 0.3)
        cor = levels.get("cortisol", 0.2)
        ade = levels.get("adenosine", 0.2)
        mel = levels.get("melatonin", 0.1)

        targets = {
            "check_in_on_focus": _clamp(0.45 * lon + 0.35 * bor + (0.20 if app_category == "coding" else 0.0), 0.0, 1.0),
            "wind_down_reminder": _clamp(0.55 * mel + 0.45 * ade, 0.0, 1.0),
            "share_curiosity": _clamp(0.55 * cur + 0.45 * novelty, 0.0, 1.0),
            "give_space": _clamp(0.75 * cor + (0.45 if suppressed else 0.0), 0.0, 1.0),
        }

        # Slow ~10 minute EMA evolution so intentions persist smoothly across hours
        alpha = 1.0 - math.exp(-dt / 600.0) if dt > 0 else 0.0
        for name, target in targets.items():
            self.activations[name] = _clamp(
                self.activations[name] + (target - self.activations[name]) * alpha,
                0.0,
                1.0,
            )

        if suppressed:
            return GoalOutput(
                active_goal="give_space",
                activation=round(self.activations["give_space"], 3),
                speak_threshold_bias=GOAL_SPEAK_BIAS["give_space"],
                tone_hint=GOAL_TONE_HINTS["give_space"],
                suppressed=True,
            )

        best_goal = max(self.activations.items(), key=lambda kv: kv[1])[0]
        return GoalOutput(
            active_goal=best_goal,
            activation=round(self.activations[best_goal], 3),
            speak_threshold_bias=GOAL_SPEAK_BIAS[best_goal],
            tone_hint=GOAL_TONE_HINTS[best_goal],
            suppressed=False,
        )

    def to_dict(self) -> Dict[str, float]:
        return {k: round(v, 4) for k, v in self.activations.items()}
