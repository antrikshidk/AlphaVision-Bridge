"""
core/alife/neural_net.py — Multi-Lobe CPU Neural Network with 3-Factor Plasticity
=================================================================================
Compact, zero-VRAM, pure-Python multi-lobe nervous system:
  - Sensory Lobe (12 neurons): receives normalized PerceptionVector.
  - Drive Lobe   (9 neurons):  receives biochemical levels.
  - Association Lobe (16 neurons): recurrent hidden lobe with lateral inhibition.
  - Attention Lobe (5 neurons): selects action:
        0: SILENT_OBSERVE
        1: SPEAK_PROACTIVE      <-- ONLY action allowed to invoke Gemini vocal cortex
        2: EXPRESS_ONLY         <-- silent MateEngine facial expression, zero LLM cost
        3: REST_NAP
        4: SEEK_CONFIRMATION

Plasticity:
  - Three-factor Hebbian learning with decaying eligibility traces:
        e_ij(t+dt) = e_ij(t) * exp(-dt / tau_e) + pre_i * post_j
        delta_w_ij = lr * rpe * e_ij
  - Turrigiano homeostatic synaptic scaling keeps incoming weight norms bounded
    so lobes neither explode into mania nor collapse into coma.
  - Adaptive refractory & cooldown gating on SPEAK_PROACTIVE prevents spam.
"""

from __future__ import annotations

import math
import random
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Tuple

from core.alife.genome import Genome, NeuralGenes

ACTION_SILENT = "SILENT_OBSERVE"
ACTION_SPEAK = "SPEAK_PROACTIVE"
ACTION_EXPRESS = "EXPRESS_ONLY"
ACTION_REST = "REST_NAP"
ACTION_SEEK = "SEEK_CONFIRMATION"

ATTENTION_ACTIONS: Tuple[str, ...] = (
    ACTION_SILENT,
    ACTION_SPEAK,
    ACTION_EXPRESS,
    ACTION_REST,
    ACTION_SEEK,
)


def _clamp(v: float, lo: float, hi: float) -> float:
    if math.isnan(v) or math.isinf(v):
        return 0.0
    return lo if v < lo else (hi if v > hi else v)


def _sigmoid(x: float) -> float:
    if x >= 18.0:
        return 1.0
    if x <= -18.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


class PlasticLayer:
    """Dense pure-Python synaptic matrix with eligibility traces & homeostatic scaling."""

    def __init__(
        self,
        in_size: int,
        out_size: int,
        rng: random.Random,
        scale: float = 0.28,
        *,
        weights: Optional[List[List[float]]] = None,
        biases: Optional[List[float]] = None,
    ):
        self.in_size = in_size
        self.out_size = out_size
        if weights is not None:
            self.weights = [[float(w) for w in row] for row in weights]
        else:
            self.weights = [
                [rng.gauss(0.0, scale) for _ in range(in_size)]
                for _ in range(out_size)
            ]
        self.biases = [float(b) for b in biases] if biases is not None else [0.0 for _ in range(out_size)]
        self.eligibility: List[List[float]] = [[0.0 for _ in range(in_size)] for _ in range(out_size)]
        self.firing_ema: List[float] = [0.35 for _ in range(out_size)]
        self.last_pre: List[float] = [0.0 for _ in range(in_size)]
        self.last_post: List[float] = [0.0 for _ in range(out_size)]

    def forward(self, pre: List[float], *, gain: float = 1.0) -> List[float]:
        self.last_pre = pre
        out: List[float] = []
        for j in range(self.out_size):
            row = self.weights[j]
            s = self.biases[j]
            for i in range(self.in_size):
                s += row[i] * pre[i]
            act = _sigmoid(s * gain)
            out.append(act)
            self.firing_ema[j] += 0.05 * (act - self.firing_ema[j])
        self.last_post = out
        return out

    def update_eligibility(self, dt_sec: float, tau_sec: float) -> None:
        decay = math.exp(-max(0.0, dt_sec) / max(1.0, tau_sec))
        pre = self.last_pre
        post = self.last_post
        for j in range(self.out_size):
            e_row = self.eligibility[j]
            pj = post[j]
            # Center post slightly around 0.35 so quiet neurons don't inflate traces
            p_centered = pj - 0.30
            for i in range(self.in_size):
                e_val = e_row[i] * decay + pre[i] * p_centered * 0.15
                e_row[i] = _clamp(e_val, -2.5, 2.5)

    def apply_three_factor_update(
        self,
        rpe: float,
        lr: float,
        w_max: float,
        weight_decay: float,
        dt_sec: float,
        scale_rate: float,
        target_rate: float,
    ) -> None:
        """Apply dopamine-modulated weight update + decay + homeostatic norm scaling."""
        decay_factor = math.exp(-max(0.0, dt_sec) * weight_decay)
        eff_lr = lr * _clamp(rpe, -1.0, 1.0)
        norm_cap = math.sqrt(self.in_size) * 0.90

        for j in range(self.out_size):
            w_row = self.weights[j]
            e_row = self.eligibility[j]
            rate_err = target_rate - self.firing_ema[j]
            self.biases[j] = _clamp(self.biases[j] + scale_rate * rate_err, -1.5, 1.5)

            sq_sum = 0.0
            for i in range(self.in_size):
                w = w_row[i] * decay_factor + eff_lr * e_row[i]
                w = _clamp(w, -w_max, w_max)
                w_row[i] = w
                sq_sum += w * w
                # Partially consume eligibility trace after dopamine delivery
                e_row[i] *= 0.65

            # Turrigiano homeostatic synaptic scaling (prevents weight explosion)
            norm = math.sqrt(sq_sum)
            if norm > norm_cap and norm > 1e-6:
                s = norm_cap / norm
                for i in range(self.in_size):
                    w_row[i] *= s

    def weight_norm(self) -> float:
        total = 0.0
        for row in self.weights:
            for w in row:
                total += w * w
        return math.sqrt(total)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "in_size": self.in_size,
            "out_size": self.out_size,
            "weights": [[round(w, 5) for w in row] for row in self.weights],
            "biases": [round(b, 5) for b in self.biases],
            "firing_ema": [round(f, 5) for f in self.firing_ema],
        }


@dataclass(frozen=True)
class NeuralDecision:
    """Output of one Attention Lobe forward pass."""

    action: str
    should_call_llm: bool
    attention_scores: Dict[str, float]
    speak_score: float
    speak_threshold: float
    refractory_level: float
    gate_reason: str


class MultiLobeNeuralNet:
    """
    Pure-Python 4-lobe A-Life brain:
      (sensory[12] + drive[9]) -> association[16] -> attention[5]
    with biologically grounded initial wiring biases so the organism starts
    coherent even on tick 1 before implicit reward learning personalizes it.
    """

    def __init__(self, genome: Genome, state: Optional[Dict[str, Any]] = None):
        self.genome = genome
        self.genes: NeuralGenes = genome.neural
        rng = random.Random(self.genes.rng_seed)

        in_dim = self.genes.sensory_size + self.genes.drive_size
        assoc_dim = self.genes.association_size
        att_dim = self.genes.attention_size

        if state and "assoc_layer" in state and "attention_layer" in state:
            al = state["assoc_layer"]
            at = state["attention_layer"]
            self.assoc_layer = PlasticLayer(
                in_dim, assoc_dim, rng, weights=al["weights"], biases=al.get("biases")
            )
            self.attention_layer = PlasticLayer(
                assoc_dim, att_dim, rng, weights=at["weights"], biases=at.get("biases")
            )
            self.refractory = _clamp(float(state.get("refractory", 0.0)), 0.0, 1.0)
            self.last_speak_ts = float(state.get("last_speak_ts", 0.0))
            self.dismissal_cooldown_bonus_sec = float(state.get("dismissal_cooldown_bonus_sec", 0.0))
            self.recent_speak_ts: Deque[float] = deque(
                [float(t) for t in state.get("recent_speak_ts", [])], maxlen=32
            )
            self.last_assoc_act = [float(x) for x in state.get("last_assoc_act", [0.0] * assoc_dim)]
        else:
            self.assoc_layer = PlasticLayer(in_dim, assoc_dim, rng, scale=0.22)
            self.attention_layer = PlasticLayer(assoc_dim, att_dim, rng, scale=0.20)
            self._seed_innate_biases()
            self.refractory = 0.0
            self.last_speak_ts = 0.0
            self.dismissal_cooldown_bonus_sec = 0.0
            self.recent_speak_ts = deque(maxlen=32)
            self.last_assoc_act = [0.0 for _ in range(assoc_dim)]

    def _seed_innate_biases(self) -> None:
        """Give the attention lobe gentle innate priors (like a newborn Norn)."""
        # Indices: 0=SILENT, 1=SPEAK, 2=EXPRESS, 3=REST, 4=SEEK
        self.attention_layer.biases[0] = 0.35   # Prefer observing silently by default
        self.attention_layer.biases[1] = -0.35  # Speaking requires real drive/salience
        self.attention_layer.biases[2] = -0.05  # Silent expressions are cheaper than speaking
        self.attention_layer.biases[3] = -0.45  # Rest only when sleep pressure rises
        self.attention_layer.biases[4] = -0.25

    def step(
        self,
        sensory: List[float],
        drives: List[float],
        dt_sec: float,
        timestamp: float,
        *,
        delta_event: str = "none",
        alertness: float = 1.0,
        quiet_threshold_offset: float = 0.0,
        context_threshold_offset: float = 0.0,
        refractory_backoff_mult: float = 1.0,
        privacy_muted: bool = False,
        is_user_present: bool = True,
        is_asleep: bool = False,
    ) -> NeuralDecision:
        dt = max(0.0, float(dt_sec))

        # Decay post-speech refractory dip analytically (slower decay under stress/dismissive tone)
        if dt > 0.0 and self.refractory > 0.0:
            eff_tau = max(30.0, self.genes.refractory_tau_sec * max(0.5, refractory_backoff_mult))
            self.refractory *= math.exp(-dt / eff_tau)

        # Gently relax adaptive dismissal cooldown bonus back toward 0 over ~6 hours
        if dt > 0.0 and self.dismissal_cooldown_bonus_sec > 0.0:
            self.dismissal_cooldown_bonus_sec *= math.exp(-dt / (3600.0 * 6.0))

        # Prune hourly speak ring buffer
        cutoff = timestamp - 3600.0
        while self.recent_speak_ts and self.recent_speak_ts[0] < cutoff:
            self.recent_speak_ts.popleft()

        combined_in = sensory + drives
        # Gain modulated gently by circadian alertness
        gain = _clamp(0.75 + 0.35 * alertness, 0.50, 1.25)

        assoc_raw = self.assoc_layer.forward(combined_in, gain=gain)
        # Soft lateral inhibition + gentle recurrence
        assoc_mean = sum(assoc_raw) / max(1, len(assoc_raw))
        assoc_act = [
            _clamp(0.85 * a + 0.15 * prev - 0.12 * assoc_mean, 0.0, 1.0)
            for a, prev in zip(assoc_raw, self.last_assoc_act)
        ]
        self.last_assoc_act = assoc_act

        att_raw = self.attention_layer.forward(assoc_act, gain=gain)

        # Unpack key biological drives (matches Genome.chemical_order)
        # 0:dop, 1:cor, 2:ser, 3:nor, 4:bor, 5:lon, 6:ade, 7:mel, 8:cur
        cortisol = drives[1]
        boredom = drives[4]
        loneliness = drives[5]
        adenosine = drives[6]
        melatonin = drives[7]
        curiosity = drives[8]
        novelty = sensory[3]
        away_return = sensory[8]
        user_chatted = sensory[7]

        # Event salience boosts SPEAK_PROACTIVE drive gracefully
        event_bonus = {
            "returned_long": 0.24,
            "returned_short": 0.10,
            "context_switch": 0.12,
            "fatigue_cue": 0.14,
            "long_idle": 0.11,
            "late_night_focus": 0.06,
            "shutdown_gap": 0.18,
            "user_chat": 0.0,  # Direct chat already goes through chat pipeline
        }.get(delta_event, 0.0)

        # Combined proactive speak score (neural logit + biological drive + event salience - refractory - cortisol brake)
        speak_score = (
            0.42 * att_raw[1]
            + self.genes.boredom_speak_bonus * boredom
            + self.genes.curiosity_speak_bonus * curiosity
            + 0.22 * loneliness
            + 0.18 * novelty
            + 0.12 * away_return
            + event_bonus
            - 0.45 * self.refractory
            - 0.20 * max(0.0, cortisol - 0.45)
            - 0.22 * max(0.0, melatonin - 0.55)
        )
        speak_score = _clamp(speak_score, 0.0, 1.0)

        express_score = _clamp(
            0.55 * att_raw[2] + 0.25 * curiosity + 0.20 * novelty + 0.15 * user_chatted,
            0.0,
            1.0,
        )
        rest_score = _clamp(0.45 * att_raw[3] + 0.35 * melatonin + 0.35 * adenosine, 0.0, 1.0)
        seek_score = _clamp(0.50 * att_raw[4] + 0.30 * loneliness, 0.0, 1.0)
        silent_score = _clamp(0.60 * att_raw[0] + 0.20 * (1.0 - speak_score), 0.0, 1.0)

        scores = {
            ACTION_SILENT: round(silent_score, 4),
            ACTION_SPEAK: round(speak_score, 4),
            ACTION_EXPRESS: round(express_score, 4),
            ACTION_REST: round(rest_score, 4),
            ACTION_SEEK: round(seek_score, 4),
        }

        # Dynamic homeostatic speech threshold
        speak_threshold = self.genes.speak_threshold + quiet_threshold_offset + context_threshold_offset
        if len(self.recent_speak_ts) >= max(1, self.genes.max_speaks_per_hour - 1):
            speak_threshold += 0.12

        # Update eligibility traces before deciding (skip during privacy mute)
        if not privacy_muted:
            self.assoc_layer.update_eligibility(dt, self.genes.eligibility_tau_sec)
            self.attention_layer.update_eligibility(dt, self.genes.eligibility_tau_sec)

        # Hard safety gates prevent spam bots, dead-night waking, and privacy intrusion
        effective_cooldown = self.genes.min_speak_cooldown_sec + self.dismissal_cooldown_bonus_sec
        elapsed_since_speak = timestamp - self.last_speak_ts if self.last_speak_ts > 0 else 1e9
        cooldown_ok = elapsed_since_speak >= effective_cooldown
        hourly_ok = len(self.recent_speak_ts) < self.genes.max_speaks_per_hour

        gate_reason = "ok"
        action = ACTION_SILENT
        if privacy_muted:
            action = ACTION_SILENT
            gate_reason = "privacy_muted"
        elif is_asleep or rest_score > 0.78:
            action = ACTION_REST
            gate_reason = "sleep_or_rest"
        elif not is_user_present and delta_event != "returned_long":
            action = ACTION_SILENT
            gate_reason = "user_absent"
        elif speak_score >= speak_threshold:
            if not cooldown_ok:
                action = ACTION_EXPRESS if express_score >= self.genes.express_threshold else ACTION_SILENT
                gate_reason = "cooldown_active"
            elif not hourly_ok:
                action = ACTION_EXPRESS if express_score >= self.genes.express_threshold else ACTION_SILENT
                gate_reason = "hourly_cap"
            else:
                action = ACTION_SPEAK
                gate_reason = "threshold_crossed"
        elif express_score >= self.genes.express_threshold:
            action = ACTION_EXPRESS
            gate_reason = "express_only"
        elif seek_score >= 0.66 and is_user_present:
            action = ACTION_SEEK
            gate_reason = "seek_cue"
        else:
            action = ACTION_SILENT
            gate_reason = "below_threshold"

        return NeuralDecision(
            action=action,
            should_call_llm=(action == ACTION_SPEAK),
            attention_scores=scores,
            speak_score=round(speak_score, 4),
            speak_threshold=round(speak_threshold, 4),
            refractory_level=round(self.refractory, 4),
            gate_reason=gate_reason,
        )

    def register_proactive_speech(self, timestamp: float) -> None:
        """Record a fired SPEAK_PROACTIVE event and apply refractory spike."""
        self.last_speak_ts = timestamp
        self.recent_speak_ts.append(timestamp)
        self.refractory = _clamp(self.refractory + self.genes.refractory_spike, 0.0, 1.0)

    def register_dismissal_backoff(self) -> None:
        """Increase adaptive post-dismissal cooldown & refractory pressure."""
        self.dismissal_cooldown_bonus_sec = _clamp(self.dismissal_cooldown_bonus_sec + 900.0, 0.0, 3600.0)
        self.refractory = _clamp(self.refractory + 0.45, 0.0, 1.0)

    def register_acceptance_relief(self) -> None:
        """Gently relax post-dismissal cooldown after positive user engagement."""
        self.dismissal_cooldown_bonus_sec = max(0.0, self.dismissal_cooldown_bonus_sec * 0.65)

    def apply_reward(self, rpe: float, confidence: float, dt_sec: float, *, event_type: str = "") -> None:
        """Apply three-factor dopamine-modulated plasticity across plastic lobes."""
        if event_type == "chat_dismissed":
            self.register_dismissal_backoff()
        elif event_type in ("fast_reply", "delayed_reply", "user_initiated"):
            self.register_acceptance_relief()

        eff_rpe = rpe * _clamp(confidence, 0.0, 1.0)
        self.assoc_layer.apply_three_factor_update(
            rpe=eff_rpe,
            lr=self.genes.learning_rate * 0.7,
            w_max=self.genes.weight_max,
            weight_decay=self.genes.weight_decay_rate,
            dt_sec=dt_sec,
            scale_rate=self.genes.synaptic_scale_rate,
            target_rate=self.genes.target_firing_rate,
        )
        self.attention_layer.apply_three_factor_update(
            rpe=eff_rpe,
            lr=self.genes.learning_rate,
            w_max=self.genes.weight_max,
            weight_decay=self.genes.weight_decay_rate,
            dt_sec=dt_sec,
            scale_rate=self.genes.synaptic_scale_rate,
            target_rate=self.genes.target_firing_rate,
        )

    def diagnostics(self) -> Dict[str, float]:
        return {
            "assoc_weight_norm": round(self.assoc_layer.weight_norm(), 4),
            "attention_weight_norm": round(self.attention_layer.weight_norm(), 4),
            "refractory": round(self.refractory, 4),
            "speaks_last_hour": float(len(self.recent_speak_ts)),
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "assoc_layer": self.assoc_layer.to_dict(),
            "attention_layer": self.attention_layer.to_dict(),
            "refractory": round(self.refractory, 6),
            "last_speak_ts": self.last_speak_ts,
            "dismissal_cooldown_bonus_sec": round(self.dismissal_cooldown_bonus_sec, 3),
            "recent_speak_ts": list(self.recent_speak_ts),
            "last_assoc_act": [round(x, 5) for x in self.last_assoc_act],
        }
