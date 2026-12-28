"""
core/alife/genome.py — Immutable/Evolvable Genetic Blueprint for AlphaVision A-Life
===================================================================================
Defines typed, Creatures-inspired gene dataclasses governing biochemistry,
circadian rhythm, neural plasticity, and implicit reward sensitivity.

Every value is strictly clamped to physiologically viable bounds so random
mutations or config overrides cannot create NaNs, instant mania, or coma.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Tuple


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else (hi if value > hi else float(value))


@dataclass(frozen=True)
class ChemicalGene:
    """Parameters governing a single biochemical channel."""

    name: str
    set_point: float        # Homeostatic baseline target in [0, 1]
    tau_sec: float          # Exponential relaxation time constant (seconds)
    emitter_gain: float     # Max rate multiplier for incoming stimuli
    km: float = 0.25        # Michaelis-Menten half-saturation constant
    floor: float = 0.0      # Hard minimum
    ceiling: float = 1.0    # Hard maximum

    def clamped(self) -> "ChemicalGene":
        return ChemicalGene(
            name=self.name,
            set_point=_clamp(self.set_point, 0.0, 1.0),
            tau_sec=_clamp(self.tau_sec, 10.0, 86400.0 * 7.0),
            emitter_gain=_clamp(self.emitter_gain, 0.01, 5.0),
            km=_clamp(self.km, 0.05, 2.0),
            floor=_clamp(self.floor, 0.0, 0.95),
            ceiling=_clamp(self.ceiling, 0.05, 1.0),
        )


@dataclass(frozen=True)
class NeuralGenes:
    """Architecture and plasticity hyperparameters for the multi-lobe CPU network."""

    sensory_size: int = 12
    drive_size: int = 9
    association_size: int = 16
    attention_size: int = 5
    rng_seed: int = 42

    # Three-factor Hebbian plasticity
    learning_rate: float = 0.025
    eligibility_tau_sec: float = 180.0
    weight_decay_rate: float = 0.00015   # Per-second gentle forgetting
    weight_max: float = 2.0
    synaptic_scale_rate: float = 0.002   # Turrigiano homeostatic scaling speed
    target_firing_rate: float = 0.35

    # Action gating / anti-spam homeostasis
    speak_threshold: float = 0.70
    express_threshold: float = 0.42
    min_speak_cooldown_sec: float = 420.0     # 7 min floor (anti-spam)
    max_speaks_per_hour: int = 4
    refractory_tau_sec: float = 660.0
    refractory_spike: float = 0.80
    boredom_speak_bonus: float = 0.28
    curiosity_speak_bonus: float = 0.24


@dataclass(frozen=True)
class CircadianGenes:
    """Two-process Borbely sleep/wake regulation parameters."""

    chronotype_phase_hours: float = 15.5     # Peak alertness around 3:30 PM
    quiet_start_hour: float = 1.0            # Default quiet hours start (1 AM)
    quiet_end_hour: float = 7.5              # Default quiet hours end (7:30 AM)
    melatonin_amplitude: float = 0.85
    adenosine_buildup_tau_sec: float = 3600.0 * 14.0
    adenosine_clear_tau_sec: float = 3600.0 * 5.5
    night_owl_adapt_rate: float = 0.004      # Very gentle phase shift under sustained late coding
    max_phase_drift_hours: float = 2.5       # Hard cap so sleep cycle never fully inverts
    quiet_threshold_penalty: float = 0.22    # Extra activation needed to speak during quiet hours


@dataclass(frozen=True)
class RewardGenes:
    """Parameters for noisy implicit reward inference (no explicit buttons)."""

    fast_reply_window_sec: float = 45.0
    delayed_reply_window_sec: float = 300.0
    ignore_timeout_sec: float = 360.0
    fast_reply_reward: float = 0.80
    delayed_reply_reward: float = 0.28
    user_initiated_reward: float = 0.60
    ignored_active_penalty: float = -0.35
    chat_dismissed_penalty: float = -0.55
    expected_reward_alpha: float = 0.08      # EMA speed for RPE baseline
    noise_shrinkage: float = 0.80            # Dampen noisy implicit updates
    min_confidence: float = 0.25


def default_chemical_genes() -> Dict[str, ChemicalGene]:
    """Balanced baseline chemical genome tuned for calm, curious companion behavior."""
    genes = [
        ChemicalGene("dopamine",       set_point=0.36, tau_sec=420.0,   emitter_gain=0.65, km=0.30, floor=0.05, ceiling=0.98),
        ChemicalGene("cortisol",       set_point=0.18, tau_sec=1500.0,  emitter_gain=0.85, km=0.28, floor=0.02, ceiling=0.95),
        ChemicalGene("serotonin",      set_point=0.52, tau_sec=1800.0,  emitter_gain=0.45, km=0.30, floor=0.08, ceiling=0.98),
        ChemicalGene("norepinephrine", set_point=0.38, tau_sec=360.0,   emitter_gain=0.60, km=0.25, floor=0.05, ceiling=0.98),
        ChemicalGene("boredom",        set_point=0.22, tau_sec=2400.0,  emitter_gain=0.55, km=0.35, floor=0.02, ceiling=0.95),
        ChemicalGene("loneliness",     set_point=0.20, tau_sec=4800.0,  emitter_gain=0.45, km=0.40, floor=0.02, ceiling=0.92),
        ChemicalGene("adenosine",      set_point=0.12, tau_sec=18000.0, emitter_gain=0.40, km=0.40, floor=0.02, ceiling=0.98),
        ChemicalGene("melatonin",      set_point=0.10, tau_sec=3600.0,  emitter_gain=0.60, km=0.25, floor=0.02, ceiling=0.98),
        ChemicalGene("curiosity",      set_point=0.32, tau_sec=720.0,   emitter_gain=0.70, km=0.28, floor=0.05, ceiling=0.98),
    ]
    return {g.name: g for g in genes}


@dataclass(frozen=True)
class Genome:
    """Complete immutable genetic specification for one AlphaVision organism."""

    version: int = 1
    species: str = "alpha_companion_v1"
    chemicals: Dict[str, ChemicalGene] = field(default_factory=default_chemical_genes)
    neural: NeuralGenes = field(default_factory=NeuralGenes)
    circadian: CircadianGenes = field(default_factory=CircadianGenes)
    reward: RewardGenes = field(default_factory=RewardGenes)

    @property
    def chemical_order(self) -> Tuple[str, ...]:
        return (
            "dopamine",
            "cortisol",
            "serotonin",
            "norepinephrine",
            "boredom",
            "loneliness",
            "adenosine",
            "melatonin",
            "curiosity",
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "species": self.species,
            "chemicals": {k: asdict(v) for k, v in self.chemicals.items()},
            "neural": asdict(self.neural),
            "circadian": asdict(self.circadian),
            "reward": asdict(self.reward),
        }

    def fingerprint(self) -> str:
        payload = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "Genome":
        chem_raw = data.get("chemicals", {})
        defaults = default_chemical_genes()
        chemicals: Dict[str, ChemicalGene] = {}
        for name, default_gene in defaults.items():
            if name in chem_raw and isinstance(chem_raw[name], dict):
                merged = {**asdict(default_gene), **chem_raw[name]}
                chemicals[name] = ChemicalGene(**merged).clamped()
            else:
                chemicals[name] = default_gene

        neural_raw = {**asdict(NeuralGenes()), **(data.get("neural") or {})}
        circ_raw = {**asdict(CircadianGenes()), **(data.get("circadian") or {})}
        rew_raw = {**asdict(RewardGenes()), **(data.get("reward") or {})}

        return Genome(
            version=int(data.get("version", 1)),
            species=str(data.get("species", "alpha_companion_v1")),
            chemicals=chemicals,
            neural=NeuralGenes(**neural_raw),
            circadian=CircadianGenes(**circ_raw),
            reward=RewardGenes(**rew_raw),
        )

    def mutate(self, rate: float = 0.05, seed: int | None = None) -> "Genome":
        """Return a gently mutated child genome while keeping homeostatic bounds safe."""
        rng = random.Random(seed)
        r = _clamp(rate, 0.0, 0.25)

        def jitter(val: float, lo: float, hi: float) -> float:
            span = (hi - lo) * r
            return _clamp(val + rng.uniform(-span, span), lo, hi)

        new_chems: Dict[str, ChemicalGene] = {}
        for name, g in self.chemicals.items():
            new_chems[name] = ChemicalGene(
                name=name,
                set_point=jitter(g.set_point, 0.05, 0.75),
                tau_sec=jitter(g.tau_sec, 60.0, 28800.0),
                emitter_gain=jitter(g.emitter_gain, 0.1, 1.5),
                km=jitter(g.km, 0.1, 0.8),
                floor=g.floor,
                ceiling=g.ceiling,
            ).clamped()

        n = self.neural
        new_neural = NeuralGenes(
            sensory_size=n.sensory_size,
            drive_size=n.drive_size,
            association_size=n.association_size,
            attention_size=n.attention_size,
            rng_seed=rng.randint(1, 1_000_000),
            learning_rate=jitter(n.learning_rate, 0.005, 0.08),
            eligibility_tau_sec=jitter(n.eligibility_tau_sec, 60.0, 600.0),
            weight_decay_rate=jitter(n.weight_decay_rate, 0.00005, 0.001),
            weight_max=n.weight_max,
            synaptic_scale_rate=jitter(n.synaptic_scale_rate, 0.0005, 0.01),
            target_firing_rate=jitter(n.target_firing_rate, 0.20, 0.50),
            speak_threshold=jitter(n.speak_threshold, 0.50, 0.78),
            express_threshold=jitter(n.express_threshold, 0.30, 0.58),
            min_speak_cooldown_sec=jitter(n.min_speak_cooldown_sec, 180.0, 900.0),
            max_speaks_per_hour=n.max_speaks_per_hour,
            refractory_tau_sec=jitter(n.refractory_tau_sec, 240.0, 900.0),
            refractory_spike=jitter(n.refractory_spike, 0.50, 0.90),
            boredom_speak_bonus=jitter(n.boredom_speak_bonus, 0.15, 0.45),
            curiosity_speak_bonus=jitter(n.curiosity_speak_bonus, 0.10, 0.40),
        )

        return Genome(
            version=self.version,
            species=self.species,
            chemicals=new_chems,
            neural=new_neural,
            circadian=self.circadian,
            reward=self.reward,
        )
