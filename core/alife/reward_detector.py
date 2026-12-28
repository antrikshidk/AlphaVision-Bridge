"""
core/alife/reward_detector.py — Noisy Implicit Reward Detector
==============================================================
Infers dopamine-like Reward Prediction Errors (RPE) strictly from implicit
human behavior (NO manual thumbs-up/down buttons):
  - Fast reply (<45s):          strong positive reward
  - Delayed reply (45s-5m):     mild positive reward
  - User initiates chat:        warm social bonus
  - Ignored while active (>6m): mild negative reward (gentle friction)
  - Ignored while AFK/offline:  CENSORED (neutral, never punish absence!)
  - Chat dismissed/irritated:   stronger negative reward

Applies noise shrinkage and confidence weighting so ambiguous desktop signals
never cause catastrophic forgetting or unstable policy swings.
"""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from typing import Any, Deque, Dict, List, Optional

from core.alife.genome import Genome, RewardGenes


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


@dataclass
class PendingUtterance:
    """Tracks a proactive remark awaiting implicit user feedback."""

    utterance_id: str
    timestamp: float
    topic_tag: str
    was_user_active: bool = True


@dataclass(frozen=True)
class RewardSignal:
    """Emitted dopamine-like reward prediction error signal."""

    timestamp: float
    event_type: str
    raw_reward: float
    expected_reward: float
    rpe: float
    confidence: float


class ImplicitRewardDetector:
    """Turns messy behavioral cues into bounded, zero-button RPE updates."""

    def __init__(self, genome: Genome, state: Optional[Dict[str, Any]] = None):
        self.genome = genome
        self.genes: RewardGenes = genome.reward
        if state:
            self.expected_reward = float(state.get("expected_reward", 0.05))
            self.pending: Deque[PendingUtterance] = deque(
                [PendingUtterance(**p) for p in state.get("pending", [])],
                maxlen=16,
            )
            self.total_signals = int(state.get("total_signals", 0))
        else:
            self.expected_reward = 0.05
            self.pending = deque(maxlen=16)
            self.total_signals = 0

    def register_proactive_utterance(
        self,
        utterance_id: str,
        timestamp: float,
        topic_tag: str = "misc",
        *,
        is_user_active: bool = True,
    ) -> None:
        self.pending.append(
            PendingUtterance(
                utterance_id=utterance_id,
                timestamp=float(timestamp),
                topic_tag=str(topic_tag),
                was_user_active=bool(is_user_active),
            )
        )

    def _emit(self, timestamp: float, event_type: str, raw_reward: float, confidence: float) -> RewardSignal:
        raw = _clamp(raw_reward, -1.0, 1.0)
        conf = _clamp(confidence, 0.0, 1.0)
        rpe = _clamp((raw - self.expected_reward) * self.genes.noise_shrinkage, -1.0, 1.0)
        alpha = self.genes.expected_reward_alpha * max(conf, self.genes.min_confidence)
        self.expected_reward = _clamp(self.expected_reward + alpha * (raw - self.expected_reward), -0.6, 0.6)
        self.total_signals += 1
        return RewardSignal(
            timestamp=timestamp,
            event_type=event_type,
            raw_reward=round(raw, 4),
            expected_reward=round(self.expected_reward, 4),
            rpe=round(rpe, 4),
            confidence=round(conf, 4),
        )

    def on_user_reply(
        self,
        timestamp: float,
        *,
        reply_length: int = 12,
        sentiment_hint: float = 0.0,
    ) -> RewardSignal:
        """Infer reward from latency & lightweight engagement cues when user replies."""
        if not self.pending:
            # User initiated conversation spontaneously
            bonus = self.genes.user_initiated_reward + 0.12 * _clamp(sentiment_hint, -1.0, 1.0)
            return self._emit(timestamp, "user_initiated", bonus, confidence=0.85)

        utt = self.pending.pop()
        # Clear any older superseded utterances gently without penalizing
        self.pending.clear()
        latency = max(0.0, timestamp - utt.timestamp)
        length_factor = _clamp(reply_length / 40.0, 0.25, 1.0)

        if latency <= self.genes.fast_reply_window_sec:
            raw = self.genes.fast_reply_reward * (0.75 + 0.25 * length_factor) + 0.18 * _clamp(sentiment_hint, -1.0, 1.0)
            return self._emit(timestamp, "fast_reply", raw, confidence=0.90)
        if latency <= self.genes.delayed_reply_window_sec:
            raw = self.genes.delayed_reply_reward * (0.70 + 0.30 * length_factor) + 0.15 * _clamp(sentiment_hint, -1.0, 1.0)
            return self._emit(timestamp, "delayed_reply", raw, confidence=0.65)
        raw = 0.15 + 0.12 * _clamp(sentiment_hint, -1.0, 1.0)
        return self._emit(timestamp, "late_reply", raw, confidence=0.45)

    def on_chat_dismissed(self, timestamp: float) -> RewardSignal:
        """User explicitly closed chat overlay / dismissed popup right after remark."""
        self.pending.clear()
        return self._emit(timestamp, "chat_dismissed", self.genes.chat_dismissed_penalty, confidence=0.80)

    def poll_timeouts(
        self,
        timestamp: float,
        *,
        is_user_present: bool,
        is_user_active: bool,
        is_offline_gap: bool = False,
    ) -> List[RewardSignal]:
        """
        Resolve expired pending utterances:
          - If user went AFK or shut down PC: CENSOR cleanly (no penalty).
          - If user stayed actively at desk and ignored > timeout: mild negative RPE.
        """
        signals: List[RewardSignal] = []
        keep: Deque[PendingUtterance] = deque(maxlen=16)

        while self.pending:
            utt = self.pending.popleft()
            age = timestamp - utt.timestamp
            if age < self.genes.ignore_timeout_sec:
                keep.append(utt)
                continue

            if is_offline_gap or not is_user_present or not utt.was_user_active:
                # Censor absent/AFK timeouts so she never learns fear of shutdowns
                continue

            conf = 0.55 if is_user_active else 0.30
            signals.append(
                self._emit(timestamp, "ignored_active", self.genes.ignored_active_penalty, confidence=conf)
            )

        self.pending = keep
        return signals

    def to_dict(self) -> Dict[str, Any]:
        return {
            "expected_reward": round(self.expected_reward, 6),
            "pending": [asdict(p) for p in self.pending],
            "total_signals": self.total_signals,
        }
