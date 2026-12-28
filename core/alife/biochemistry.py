"""
core/alife/biochemistry.py — Homeostatic Biochemical Tank (Creatures-Inspired)
==============================================================================
Implements continuous-time neurochemical dynamics with:
  1. Exact closed-form Ornstein-Uhlenbeck relaxation (stable even across 10-hour
     offline shutdown gaps with zero Euler blowup).
  2. Michaelis-Menten receptor saturation (diminishing returns near bounds).
  3. Mutual antagonism & negative feedback (serotonin buffers cortisol;
     cortisol dampens tonic dopamine; adenosine/melatonin quiet arousal & boredom).
  4. Hard physiological clamping to [floor, ceiling] and NaN/Inf guards.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from core.alife.genome import ChemicalGene, Genome


def _clamp(value: float, lo: float, hi: float) -> float:
    if math.isnan(value) or math.isinf(value):
        return lo
    return lo if value < lo else (hi if value > hi else value)


@dataclass
class BiochemistryState:
    """Mutable chemical concentrations in [0.0, 1.0]."""

    levels: Dict[str, float]

    def get(self, name: str, default: float = 0.0) -> float:
        return self.levels.get(name, default)

    def as_vector(self, order: Tuple[str, ...]) -> List[float]:
        return [self.levels.get(k, 0.0) for k in order]

    def to_dict(self) -> Dict[str, float]:
        return {k: round(float(v), 6) for k, v in self.levels.items()}


class BiochemistryEngine:
    """Homeostatic chemical simulator with analytical relaxation and antagonism."""

    def __init__(self, genome: Genome, initial_levels: Optional[Dict[str, float]] = None):
        self.genome = genome
        levels: Dict[str, float] = {}
        for name in genome.chemical_order:
            gene = genome.chemicals[name]
            val = gene.set_point if initial_levels is None else float(initial_levels.get(name, gene.set_point))
            levels[name] = _clamp(val, gene.floor, gene.ceiling)
        self.state = BiochemistryState(levels=levels)

    @property
    def levels(self) -> Dict[str, float]:
        return self.state.levels

    def get_vector(self) -> List[float]:
        return self.state.as_vector(self.genome.chemical_order)

    def emit(self, chemical: str, intensity: float) -> float:
        """
        Apply a saturating receptor-gated impulse to a chemical channel.
        Positive intensity pushes toward ceiling via Michaelis-Menten saturation;
        negative intensity pushes toward floor proportionally.
        """
        gene = self.genome.chemicals.get(chemical)
        if gene is None or math.isnan(intensity) or math.isinf(intensity) or intensity == 0.0:
            return self.state.levels.get(chemical, 0.0)

        x = self.state.levels[chemical]
        if intensity > 0.0:
            headroom = max(0.0, gene.ceiling - x)
            sat = headroom / (gene.km + headroom) if (gene.km + headroom) > 0 else 0.0
            delta = intensity * gene.emitter_gain * sat
            x = x + delta
        else:
            room_down = max(0.0, x - gene.floor)
            sat = room_down / (gene.km + room_down) if (gene.km + room_down) > 0 else 0.0
            delta = intensity * gene.emitter_gain * sat
            x = x + delta

        x = _clamp(x, gene.floor, gene.ceiling)
        self.state.levels[chemical] = x
        return x

    def step(
        self,
        dt_sec: float,
        *,
        is_user_present: bool = True,
        is_user_active: bool = True,
        novelty: float = 0.0,
        cognitive_load: float = 0.0,
        melatonin_target: Optional[float] = None,
        adenosine_target: Optional[float] = None,
        is_asleep: bool = False,
    ) -> Dict[str, float]:
        """
        Advance biochemistry by `dt_sec` seconds.
        Uses exact closed-form exponential relaxation toward dynamic,
        antagonist-coupled set-points so even 10-hour shutdown gaps remain
        mathematically exact and bounded.
        """
        dt = max(0.0, float(dt_sec))
        if dt <= 0.0:
            return dict(self.state.levels)

        lv = self.state.levels
        genes = self.genome.chemicals

        # Snapshot pre-step antagonists for symmetric coupling
        dop = lv["dopamine"]
        cor = lv["cortisol"]
        ser = lv["serotonin"]
        nor = lv["norepinephrine"]
        ade = lv["adenosine"]
        mel = lv["melatonin"]

        # Dynamic sleep pressure & melatonin targets from circadian process
        target_mel = genes["melatonin"].set_point if melatonin_target is None else _clamp(melatonin_target, 0.02, 0.98)
        target_ade = genes["adenosine"].set_point if adenosine_target is None else _clamp(adenosine_target, 0.02, 0.98)

        # Sleep damping: high melatonin/adenosine quiets arousal & deprivation drives
        sleep_damp = 1.0 - 0.65 * max(mel, ade * 0.8) if not is_asleep else 0.20

        # Homeostatic antagonist-modulated targets
        target_dop = _clamp(
            genes["dopamine"].set_point
            - 0.14 * max(0.0, cor - 0.35)
            + 0.08 * max(0.0, ser - 0.50),
            genes["dopamine"].floor,
            genes["dopamine"].ceiling,
        )
        target_cor = _clamp(
            genes["cortisol"].set_point
            - 0.06 * max(0.0, ser - 0.50)
            + (0.10 * cognitive_load if (is_user_active and not is_asleep) else 0.0),
            genes["cortisol"].floor,
            genes["cortisol"].ceiling,
        )
        target_ser = _clamp(
            genes["serotonin"].set_point
            - 0.10 * max(0.0, cor - 0.40)
            + (0.05 if is_asleep else 0.0),
            genes["serotonin"].floor,
            genes["serotonin"].ceiling,
        )
        target_nor = _clamp(
            (genes["norepinephrine"].set_point + 0.25 * novelty + 0.12 * cognitive_load) * sleep_damp
            + (0.12 * cor if not is_asleep else 0.0),
            genes["norepinephrine"].floor,
            genes["norepinephrine"].ceiling,
        )

        # Boredom rises gently when user is present & idle/routine (low novelty),
        # clears/relaxes during sleep or high novelty.
        if is_asleep:
            target_bor = genes["boredom"].floor + 0.05
        elif not is_user_present:
            target_bor = genes["boredom"].set_point + 0.18 * sleep_damp
        else:
            routine = max(0.0, 1.0 - 1.6 * novelty)
            target_bor = genes["boredom"].set_point + 0.42 * routine * sleep_damp

        # Loneliness rises slowly when awake & unattended; relaxes during sleep/offline rest
        if is_asleep:
            target_lon = genes["loneliness"].set_point * 0.7
        elif is_user_present and is_user_active:
            target_lon = genes["loneliness"].set_point + 0.34 * sleep_damp
        else:
            target_lon = genes["loneliness"].set_point + 0.18 * sleep_damp

        # Curiosity rises with novelty and mild dopamine, dampened by cortisol & fatigue
        target_cur = _clamp(
            (genes["curiosity"].set_point + 0.48 * novelty + 0.16 * max(0.0, dop - 0.35)) * sleep_damp
            - 0.15 * max(0.0, cor - 0.45),
            genes["curiosity"].floor,
            genes["curiosity"].ceiling,
        )

        targets = {
            "dopamine": target_dop,
            "cortisol": target_cor,
            "serotonin": target_ser,
            "norepinephrine": target_nor,
            "boredom": _clamp(target_bor, genes["boredom"].floor, genes["boredom"].ceiling),
            "loneliness": _clamp(target_lon, genes["loneliness"].floor, genes["loneliness"].ceiling),
            "adenosine": target_ade,
            "melatonin": target_mel,
            "curiosity": target_cur,
        }

        # Exact closed-form exponential relaxation per channel
        for name, target in targets.items():
            g: ChemicalGene = genes[name]
            alpha = 1.0 - math.exp(-dt / max(1.0, g.tau_sec))
            new_val = lv[name] + (target - lv[name]) * alpha
            lv[name] = _clamp(new_val, g.floor, g.ceiling)

        return dict(lv)

    def apply_reward(self, rpe: float, confidence: float = 1.0, *, event_type: str = "") -> None:
        """
        Translate a dopamine-like Reward Prediction Error (RPE) into
        coupled biochemical adjustments.
        """
        c = _clamp(confidence, 0.0, 1.0)
        eff = _clamp(rpe, -1.0, 1.0) * c
        if eff > 0.0:
            self.emit("dopamine", 0.55 * eff)
            self.emit("serotonin", 0.35 * eff)
            self.emit("cortisol", -0.18 * eff)
            self.emit("loneliness", -0.45 * eff)
            self.emit("boredom", -0.20 * eff)
        elif eff < 0.0:
            mag = -eff
            # Stronger cortisol reactivity on explicit dismissal vs passive ignore
            cor_mult = 1.15 if event_type == "chat_dismissed" else 0.85
            self.emit("dopamine", -0.35 * mag)
            self.emit("cortisol", cor_mult * mag)
            self.emit("serotonin", -0.24 * mag)
            self.emit("curiosity", -0.20 * mag)

    def apply_context_modulators(self, receptor_impulses: Dict[str, float]) -> None:
        """Apply SFW activity-context and user-tone receptor spikes."""
        for chem, intensity in receptor_impulses.items():
            if intensity != 0.0 and chem in self.state.levels:
                self.emit(chem, float(intensity))

    def on_proactive_speech(self) -> None:
        """Post-speech discharge so talking satisfies drive instead of looping."""
        self.emit("boredom", -0.38)
        self.emit("curiosity", -0.24)
        self.emit("loneliness", -0.12)
        self.emit("norepinephrine", 0.08)

    def on_user_interaction(self, is_chat_initiated: bool = False) -> None:
        """Immediate warmth/presence signal on direct user interaction."""
        self.emit("loneliness", -0.42 if is_chat_initiated else -0.30)
        self.emit("boredom", -0.25)
        self.emit("serotonin", 0.22 if is_chat_initiated else 0.14)
        self.emit("dopamine", 0.18 if is_chat_initiated else 0.10)

    def dominant_mood(self) -> str:
        """Map biochemical landscape to a compact AlphaVision mood descriptor."""
        lv = self.state.levels
        if lv["melatonin"] > 0.56 or lv["adenosine"] > 0.62:
            return "sleepy"
        if lv["cortisol"] > 0.44:
            return "annoyed"
        if lv["cortisol"] > 0.30 and lv["serotonin"] < 0.54:
            return "guarded"
        if lv["dopamine"] > 0.40 and lv["serotonin"] > 0.52:
            return "warm"
        if lv["curiosity"] > 0.32 and lv["norepinephrine"] > 0.36:
            return "curious"
        if lv["boredom"] > 0.39:
            return "restless"
        if lv["loneliness"] > 0.35:
            return "wistful"
        if lv["serotonin"] > 0.54:
            return "calm"
        return "attentive"

    def expression_bias(self) -> str:
        """Map biochemistry strictly to AlphaVision's supported [[EXPR: ...]] tags."""
        mood = self.dominant_mood()
        return {
            "warm": "happy",
            "curious": "smug",
            "annoyed": "annoyed",
            "guarded": "annoyed",
            "tense": "annoyed",
            "restless": "neutral",
            "wistful": "sorrow",
            "sleepy": "neutral",
            "calm": "neutral",
            "attentive": "neutral",
        }.get(mood, "neutral")
