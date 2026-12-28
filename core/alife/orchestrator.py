"""
core/alife/orchestrator.py — AlphaVision A-Life Nervous System Orchestrator
===========================================================================
Coordinates all CPU-only subsystems on every tick (< 2 ms/tick target):
  PerceptionTransducer -> CircadianEngine -> BiochemistryEngine
      -> MultiLobeNeuralNet -> ImplicitRewardDetector -> ALifePersistence

Vocal Cortex Gate:
  Gemini (via reaction_engine.py / brain.py) is strictly the vocal cortex.
  `TickResult.should_call_llm` is True ONLY when the Attention Lobe fires
  `SPEAK_PROACTIVE`. Silent facial expressions (`EXPRESS_ONLY`) can be
  forwarded to MateEngine :8787 with zero LLM/GPU cost.

Prompt-Tag & JSON Interface for reaction_engine.py:
  - `to_vocal_cortex_packet()` returns a JSON-serializable dict with exact
    `expression_bias` matching reaction_engine.SUPPORTED_EXPRESSIONS,
    `mood_label`, `energy`, `tone_hint`, `prompt_tags`, and `biochemistry`.
  - `parse_alife_tags(raw_text)` extracts `[[ALIFE_STATE: ...]]` metadata cleanly
    alongside `[[EXPR: ...]]` tags.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.alife.biochemistry import BiochemistryEngine
from core.alife.circadian import CircadianEngine, CircadianOutput, CircadianState
from core.alife.genome import Genome
from core.alife.goals import GoalEngine, GoalOutput
from core.alife.memory import EpisodicMemoryStore, EpisodicTrace
from core.alife.neural_net import (
    ACTION_EXPRESS,
    ACTION_REST,
    ACTION_SEEK,
    ACTION_SILENT,
    ACTION_SPEAK,
    MultiLobeNeuralNet,
    NeuralDecision,
)
from core.alife.perception import PerceptionTransducer, SensoryVector, TelemetryEvent
from core.alife.persistence import ALifePersistence
from core.alife.reward_detector import ImplicitRewardDetector, RewardSignal

_ALIFE_TAG_RE = re.compile(r"\[\[ALIFE_STATE:\s*(\{.*?\})\s*\]\]", re.IGNORECASE | re.DOTALL)

_TONE_HINTS: Dict[str, str] = {
    "warm": "warm, lightly affectionate, relaxed",
    "curious": "alert, dryly curious, observant",
    "annoyed": "brief, cool, slightly irritated, low-energy",
    "guarded": "reserved, cautious, concise, low-pressure",
    "tense": "brief, slightly guarded, low-pressure",
    "restless": "playfully bored, teasing, concise",
    "wistful": "soft, understated, glad to reconnect",
    "sleepy": "quiet, drowsy, gentle, very brief",
    "calm": "steady, serene, understated",
    "attentive": "sharp, natural, concise",
}


def parse_alife_tags(raw_text: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Strip and parse an optional [[ALIFE_STATE: {...}]] JSON tag from prompt/reply text."""
    if not raw_text:
        return "", None
    match = _ALIFE_TAG_RE.search(raw_text)
    if not match:
        return raw_text, None
    payload: Optional[Dict[str, Any]] = None
    try:
        parsed = json.loads(match.group(1))
        if isinstance(parsed, dict):
            payload = parsed
    except json.JSONDecodeError:
        payload = None
    clean = _ALIFE_TAG_RE.sub("", raw_text).strip()
    return clean, payload


@dataclass(frozen=True)
class VocalCortexPacket:
    """Clean JSON/prompt-tag contract consumed by reaction_engine.py."""

    action: str
    should_call_llm: bool
    allow_screenshots: bool
    privacy_muted: bool
    app_category: str
    user_tone: str
    utterance_id: Optional[str]
    delta_event: str
    mood: str
    expression_bias: str
    tone_hint: str
    sleep_state: str
    energy: float
    prompt_tags: str
    biochemistry: Dict[str, float]
    speak_score: float
    speak_threshold: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"), sort_keys=True)


@dataclass(frozen=True)
class TickResult:
    """Full structured output of one ALifeOrchestrator.tick()."""

    timestamp: float
    dt_sec: float
    tick_ms: float
    offline_gap_sec: float
    action: str
    should_call_llm: bool
    allow_screenshots: bool
    privacy_muted: bool
    app_category: str
    expression_only: bool
    expression_bias: str
    mood: str
    sleep_state: str
    delta_event: str
    gate_reason: str
    emitted_rewards: List[RewardSignal]
    vocal_packet: VocalCortexPacket
    decision: NeuralDecision
    circadian: CircadianOutput


class ALifeOrchestrator:
    """Single-object CPU-only A-Life nervous system for AlphaVision-Bridge."""

    def __init__(
        self,
        *,
        persistence_path: Optional[str | Path] = None,
        genome: Optional[Genome] = None,
        auto_load: bool = True,
        save_every_ticks: int = 12,
        async_persistence: bool = True,
        flush_interval_sec: float = 30.0,
    ):
        self.persistence = (
            ALifePersistence(
                persistence_path,
                async_writer=async_persistence,
                flush_interval_sec=flush_interval_sec,
            )
            if persistence_path is not None
            else None
        )
        self.save_every_ticks = max(1, int(save_every_ticks))
        self._dirty = False
        self._last_enqueue_ts: float = 0.0
        self.flush_interval_sec = max(0.5, float(flush_interval_sec))
        self.tick_count: int = 0
        self.last_timestamp: float = 0.0
        self.last_action: str = ACTION_SILENT
        self.last_reward_event: str = "none"
        self.active_goal: str = "share_curiosity"
        self.goal_suppressed: bool = False
        self._last_app_category: str = "idle"
        self._last_privacy_muted: bool = False

        loaded: Optional[Dict[str, Any]] = None
        if auto_load and self.persistence is not None:
            loaded = self.persistence.load_snapshot()

        if loaded and isinstance(loaded.get("genome"), dict):
            self.genome = Genome.from_dict(loaded["genome"])
        else:
            self.genome = genome or Genome()

        self.biochemistry = BiochemistryEngine(
            self.genome,
            initial_levels=(loaded.get("biochemistry") if loaded else None),
        )
        self.memory = EpisodicMemoryStore()
        if loaded and isinstance(loaded.get("episodic_memory"), list):
            self.memory.load_list(loaded["episodic_memory"])
        self.goals = GoalEngine(
            initial=(loaded.get("goals") if loaded and isinstance(loaded.get("goals"), dict) else None)
        )
        self.circadian = CircadianEngine(
            self.genome,
            state=(CircadianState.from_dict(loaded["circadian"]) if loaded and loaded.get("circadian") else None),
        )
        self.perception = PerceptionTransducer()
        if loaded and isinstance(loaded.get("perception"), dict):
            self.perception.load_dict(loaded["perception"])

        self.neural_net = MultiLobeNeuralNet(
            self.genome,
            state=(loaded.get("neural_net") if loaded else None),
        )
        self.reward_detector = ImplicitRewardDetector(
            self.genome,
            state=(loaded.get("reward_detector") if loaded else None),
        )

        if loaded:
            self.tick_count = int(loaded.get("tick_count", 0))
            self.last_timestamp = float(loaded.get("last_timestamp", 0.0))

    def _apply_reward_signal(self, signal: RewardSignal, dt_sec: float) -> None:
        self.last_reward_event = signal.event_type
        self.biochemistry.apply_reward(signal.rpe, confidence=signal.confidence, event_type=signal.event_type)
        self.neural_net.apply_reward(signal.rpe, confidence=signal.confidence, dt_sec=dt_sec, event_type=signal.event_type)
        # Record emotionally salient feedback episodes (strictly blocked during privacy_muted)
        if not self._last_privacy_muted and self._last_app_category != "private_browsing":
            sal_map = {"fast_reply": 0.85, "chat_dismissed": 0.82, "ignored_active": 0.55, "delayed_reply": 0.45, "user_initiated": 0.80}
            sal = sal_map.get(signal.event_type, 0.30)
            lv = self.biochemistry.levels
            arousal = min(1.0, 0.55 * lv["norepinephrine"] + 0.45 * lv["cortisol"])
            self.memory.record(
                timestamp=signal.timestamp,
                app_category=self._last_app_category,
                summary=f"{signal.event_type} during {self._last_app_category}",
                mood=self.biochemistry.dominant_mood(),
                valence=signal.raw_reward,
                arousal=arousal,
                salience=sal,
                privacy_muted=self._last_privacy_muted,
            )
        self._dirty = True
        if self.persistence is not None:
            self.persistence.append_reward_event(
                timestamp=signal.timestamp,
                event_type=signal.event_type,
                raw_reward=signal.raw_reward,
                rpe=signal.rpe,
                confidence=signal.confidence,
            )
            dirty_mem = self.memory.pop_dirty()
            if dirty_mem:
                self.persistence.append_episodic_traces(dirty_mem)

    def tick(self, telemetry: Optional[TelemetryEvent] = None, *, now: Optional[float] = None) -> TickResult:
        """Advance the entire A-Life nervous system by one CPU-only step."""
        t0 = time.perf_counter()
        ts = float(time.time() if now is None else now)

        if self.last_timestamp <= 0.0:
            dt_sec = 5.0
        else:
            dt_sec = max(0.0, ts - self.last_timestamp)

        base_event = telemetry or TelemetryEvent()
        offline_gap = max(base_event.offline_gap_sec, dt_sec if dt_sec >= 1800.0 else 0.0)
        is_offline_gap = offline_gap >= 1800.0

        if offline_gap > base_event.offline_gap_sec:
            event = TelemetryEvent(
                activity_tag=base_event.activity_tag,
                idle_seconds=base_event.idle_seconds,
                face_present=base_event.face_present,
                fatigue_cue=base_event.fatigue_cue,
                user_chatted=base_event.user_chatted,
                is_late_night=base_event.is_late_night,
                offline_gap_sec=offline_gap,
                active_window=base_event.active_window,
                app_category=base_event.app_category,
                user_tone=base_event.user_tone,
                extra=base_event.extra,
            )
        else:
            event = base_event

        # 1. Sensory transduction (CPU-only, habituation-filtered + SFW context mapping)
        sensory: SensoryVector = self.perception.encode(event, dt_sec)
        self._last_app_category = sensory.app_category
        self._last_privacy_muted = sensory.privacy_muted

        # 2. Circadian pacemaker & Process S sleep pressure
        circ: CircadianOutput = self.circadian.step(
            timestamp=ts,
            dt_sec=dt_sec,
            is_user_active=sensory.is_user_active,
            is_offline_gap=is_offline_gap,
        )

        # 3. Poll implicit reward timeouts (censor AFK/offline gaps!)
        emitted_rewards = self.reward_detector.poll_timeouts(
            timestamp=ts,
            is_user_present=sensory.is_user_present,
            is_user_active=sensory.is_user_active,
            is_offline_gap=is_offline_gap,
        )
        for sig in emitted_rewards:
            self._apply_reward_signal(sig, dt_sec)

        # 4. Exact homeostatic biochemical relaxation + context/tone receptor spikes
        self.biochemistry.step(
            dt_sec=dt_sec,
            is_user_present=sensory.is_user_present,
            is_user_active=sensory.is_user_active,
            novelty=sensory.novelty,
            cognitive_load=sensory.cognitive_load,
            melatonin_target=circ.melatonin_target,
            adenosine_target=circ.adenosine_target,
            is_asleep=(circ.sleep_state == "asleep"),
        )
        if sensory.receptor_impulses:
            self.biochemistry.apply_context_modulators(sensory.receptor_impulses)

        # 4b. Lightweight evolving internal goal / intention loop
        goal_out: GoalOutput = self.goals.step(
            dt_sec=dt_sec,
            levels=self.biochemistry.levels,
            app_category=sensory.app_category,
            is_quiet_hours=circ.is_quiet_hours,
            privacy_muted=sensory.privacy_muted,
            novelty=sensory.novelty,
        )
        self.active_goal = goal_out.active_goal
        self.goal_suppressed = goal_out.suppressed

        # 5. Multi-lobe neural decision (privacy gate forces SILENT & blocks screenshots/LLM)
        drive_vec = self.biochemistry.get_vector()
        decision: NeuralDecision = self.neural_net.step(
            sensory=sensory.values,
            drives=drive_vec,
            dt_sec=dt_sec,
            timestamp=ts,
            delta_event=sensory.delta_event,
            alertness=circ.alertness_multiplier,
            quiet_threshold_offset=circ.speech_threshold_offset,
            context_threshold_offset=sensory.context_speak_offset + goal_out.speak_threshold_bias,
            refractory_backoff_mult=sensory.refractory_backoff_mult,
            privacy_muted=sensory.privacy_muted,
            is_user_present=sensory.is_user_present,
            is_asleep=(circ.sleep_state == "asleep"),
        )

        utterance_id: Optional[str] = None
        memory_hint = ""
        if decision.should_call_llm and not sensory.privacy_muted:
            utterance_id = uuid.uuid4().hex[:12]
            self.neural_net.register_proactive_speech(ts)
            self.biochemistry.on_proactive_speech()
            self.reward_detector.register_proactive_utterance(
                utterance_id=utterance_id,
                timestamp=ts,
                topic_tag=sensory.activity_tag,
                is_user_active=sensory.is_user_active,
            )
            # Retrieve top-3 relevant memories ONLY on SPEAK_PROACTIVE (never on privacy_muted)
            recalled = self.memory.retrieve_relevant(
                ts,
                app_category=sensory.app_category,
                mood=self.biochemistry.dominant_mood(),
                limit=3,
            )
            memory_hint = EpisodicMemoryStore.format_prompt_hint(recalled)
            # Record proactive speaking episode (low/medium salience unless high-emotion event)
            lv = self.biochemistry.levels
            sal = 0.65 if (sensory.delta_event in ("returned_long", "late_night_focus", "shutdown_gap")) else 0.28
            self.memory.record(
                timestamp=ts,
                app_category=sensory.app_category,
                summary=f"{goal_out.active_goal}: {sensory.delta_event} in {sensory.app_category}",
                mood=self.biochemistry.dominant_mood(),
                valence=max(-1.0, min(1.0, lv["dopamine"] - lv["cortisol"])),
                arousal=max(0.0, min(1.0, 0.5 * lv["norepinephrine"] + 0.5 * lv["curiosity"])),
                salience=sal,
                privacy_muted=sensory.privacy_muted,
            )
            if self.persistence is not None:
                dirty_mem = self.memory.pop_dirty()
                if dirty_mem:
                    self.persistence.append_episodic_traces(dirty_mem)

        # 6. Build clean JSON/prompt-tag interface for reaction_engine.py
        mood = self.biochemistry.dominant_mood()
        expr_bias = self.biochemistry.expression_bias()
        packet = self._build_vocal_packet(
            decision=decision,
            delta_event=sensory.delta_event,
            mood=mood,
            expr_bias=expr_bias,
            sleep_state=circ.sleep_state,
            utterance_id=utterance_id,
            app_category=sensory.app_category,
            user_tone=sensory.user_tone,
            privacy_muted=sensory.privacy_muted,
            goal_tone_hint=goal_out.tone_hint,
            memory_hint=memory_hint,
        )

        self.last_timestamp = ts
        self.last_action = decision.action
        self.tick_count += 1
        self._dirty = True
        # Off-hot-path persistence: only hand snapshot to background queue when interval elapsed
        if self.persistence is not None:
            mono = time.monotonic()
            if (mono - self._last_enqueue_ts) >= self.flush_interval_sec:
                if self.persistence.async_writer:
                    self._last_enqueue_ts = mono
                    self._dirty = False
                    self.persistence.save_snapshot(self.snapshot(), sync=False)
                elif self.tick_count % self.save_every_ticks == 0:
                    self._last_enqueue_ts = mono
                    self._dirty = False
                    self.persistence.save_snapshot(self.snapshot(), sync=True)

        tick_ms = (time.perf_counter() - t0) * 1000.0
        return TickResult(
            timestamp=ts,
            dt_sec=dt_sec,
            tick_ms=tick_ms,
            offline_gap_sec=offline_gap,
            action=decision.action,
            should_call_llm=(decision.should_call_llm and not sensory.privacy_muted),
            allow_screenshots=(not sensory.privacy_muted),
            privacy_muted=sensory.privacy_muted,
            app_category=sensory.app_category,
            expression_only=(decision.action == ACTION_EXPRESS and not sensory.privacy_muted),
            expression_bias=expr_bias,
            mood=mood,
            sleep_state=circ.sleep_state,
            delta_event=sensory.delta_event,
            gate_reason=decision.gate_reason,
            emitted_rewards=emitted_rewards,
            vocal_packet=packet,
            decision=decision,
            circadian=circ,
        )

    def _build_vocal_packet(
        self,
        *,
        decision: NeuralDecision,
        delta_event: str,
        mood: str,
        expr_bias: str,
        sleep_state: str,
        utterance_id: Optional[str],
        app_category: str = "idle",
        user_tone: str = "",
        privacy_muted: bool = False,
        goal_tone_hint: str = "",
        memory_hint: str = "",
    ) -> VocalCortexPacket:
        lv = self.biochemistry.levels
        energy = round(max(0.0, min(1.0, 0.55 * lv["norepinephrine"] + 0.45 * (1.0 - lv["adenosine"]))), 3)
        base_tone = _TONE_HINTS.get(mood, "natural, concise")
        tone_hint = f"{base_tone}; intention: {goal_tone_hint}" if goal_tone_hint else base_tone
        compact_state = {
            "id": utterance_id,
            "mood": mood,
            "expr": expr_bias,
            "sleep": sleep_state,
            "energy": energy,
            "event": delta_event,
            "cat": app_category,
            "goal": self.active_goal,
            "mute": privacy_muted,
        }
        prompt_tags = f"[[EXPR: {expr_bias}]] [[ALIFE_STATE: {json.dumps(compact_state, separators=(',', ':'))}]]"
        if memory_hint and decision.should_call_llm and not privacy_muted:
            prompt_tags = f"{prompt_tags} {memory_hint}"
        return VocalCortexPacket(
            action=decision.action,
            should_call_llm=(decision.should_call_llm and not privacy_muted),
            allow_screenshots=(not privacy_muted),
            privacy_muted=privacy_muted,
            app_category=app_category,
            user_tone=user_tone,
            utterance_id=utterance_id,
            delta_event=delta_event,
            mood=mood,
            expression_bias=expr_bias,
            tone_hint=tone_hint,
            sleep_state=sleep_state,
            energy=energy,
            prompt_tags=prompt_tags,
            biochemistry=self.biochemistry.state.to_dict(),
            speak_score=decision.speak_score,
            speak_threshold=decision.speak_threshold,
        )

    def record_user_reply(
        self,
        *,
        now: Optional[float] = None,
        reply_length: int = 12,
        sentiment_hint: float = 0.0,
    ) -> RewardSignal:
        """Record an implicit user reply (fast, delayed, or user-initiated)."""
        ts = float(time.time() if now is None else now)
        is_init = len(self.reward_detector.pending) == 0
        self.biochemistry.on_user_interaction(is_chat_initiated=is_init)
        sig = self.reward_detector.on_user_reply(ts, reply_length=reply_length, sentiment_hint=sentiment_hint)
        self._apply_reward_signal(sig, dt_sec=1.0)
        return sig

    def record_chat_dismissed(self, *, now: Optional[float] = None) -> RewardSignal:
        """Record an implicit dismissal (e.g. closing chat box right after remark)."""
        ts = float(time.time() if now is None else now)
        sig = self.reward_detector.on_chat_dismissed(ts)
        self._apply_reward_signal(sig, dt_sec=1.0)
        return sig

    def snapshot(self) -> Dict[str, Any]:
        return {
            "genome": self.genome.to_dict(),
            "genome_fingerprint": self.genome.fingerprint(),
            "biochemistry": self.biochemistry.state.to_dict(),
            "circadian": self.circadian.state.to_dict(),
            "perception": self.perception.to_dict(),
            "neural_net": self.neural_net.to_dict(),
            "reward_detector": self.reward_detector.to_dict(),
            "goals": self.goals.to_dict(),
            "episodic_memory": self.memory.to_list()[-60:],
            "tick_count": self.tick_count,
            "last_timestamp": self.last_timestamp,
        }

    def reset_state(self) -> None:
        """Reset organism biochemistry, circadian clock, neural net, goals, memory, and reward tracker cleanly."""
        self.biochemistry = BiochemistryEngine(self.genome)
        self.circadian = CircadianEngine(self.genome)
        self.perception = PerceptionTransducer()
        self.neural_net = MultiLobeNeuralNet(self.genome)
        self.reward_detector = ImplicitRewardDetector(self.genome)
        self.memory = EpisodicMemoryStore()
        self.goals = GoalEngine()
        self.tick_count = 0
        self.last_timestamp = 0.0
        self.last_action = ACTION_SILENT
        self.last_reward_event = "none"
        self.active_goal = "share_curiosity"
        self.goal_suppressed = False
        self.save(sync=True)

    def save(self, *, sync: bool = True) -> None:
        """Persist current snapshot immediately (sync=True) or enqueue asynchronously."""
        if self.persistence is not None:
            self._dirty = False
            self.persistence.save_snapshot(self.snapshot(), sync=sync)

    def flush(self) -> None:
        if self.persistence is not None:
            self.save(sync=True)
            self.persistence.flush()

    def close(self) -> None:
        if self.persistence is not None:
            self.persistence.close()
            self.save(sync=True)
