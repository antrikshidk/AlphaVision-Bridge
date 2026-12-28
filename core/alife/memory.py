"""
core/alife/memory.py — Episodic Memory with Ebbinghaus Forgetting Curve
=======================================================================
Zero-VRAM, pure-Python episodic memory store flushed asynchronously off the
hot tick() path into SQLite (`episodic_memory` table).

Privacy & Safety:
  - Hard privacy gate: NEVER stores a trace when `privacy_muted=True` or
    `app_category == "private_browsing"`.
  - Always runs local `scrub_pii()` on summaries before storage or retrieval.

Forgetting Curve (Ebbinghaus with emotional salience + spacing effect):
  R(t) = salience * exp(-age / (base_tau * (1 + 2.5 * salience) * (1 + 0.35 * recall_count)))
Low-salience trivia fades and prunes automatically; high-salience moments
(late-night debugging, fast replies, repeated dismissals) persist for days.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from core.privacy_shield import scrub_pii


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


@dataclass
class EpisodicTrace:
    """Compact emotional/contextual memory trace."""

    trace_id: str
    timestamp: float
    app_category: str
    summary: str
    mood: str
    valence: float        # [-1.0, 1.0]
    arousal: float        # [0.0, 1.0]
    salience: float       # [0.0, 1.0]
    recall_count: int = 0
    last_recalled_ts: float = 0.0

    def retention(self, now: float, base_tau_sec: float = 3600.0 * 28.0) -> float:
        """Compute current Ebbinghaus retention score.

        High-salience emotional moments persist meaningfully across weeks (~19% at 30d),
        while low-salience trivia decays rapidly and gets pruned automatically.
        """
        age = max(0.0, now - self.timestamp)
        sal_boost = 1.0 + 6.5 * _clamp(self.salience, 0.0, 1.0)
        emo_boost = 1.0 + 1.2 * abs(_clamp(self.valence, -1.0, 1.0))
        recall_boost = 1.0 + 0.45 * min(self.recall_count, 10)
        eff_tau = max(600.0, base_tau_sec * sal_boost * emo_boost * recall_boost)
        return self.salience * math.exp(-age / eff_tau)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "EpisodicTrace":
        return EpisodicTrace(
            trace_id=str(data.get("trace_id", uuid.uuid4().hex[:10])),
            timestamp=float(data.get("timestamp", 0.0)),
            app_category=str(data.get("app_category", "idle")),
            summary=scrub_pii(str(data.get("summary", ""))),
            mood=str(data.get("mood", "attentive")),
            valence=_clamp(float(data.get("valence", 0.0)), -1.0, 1.0),
            arousal=_clamp(float(data.get("arousal", 0.5)), 0.0, 1.0),
            salience=_clamp(float(data.get("salience", 0.3)), 0.0, 1.0),
            recall_count=int(data.get("recall_count", 0)),
            last_recalled_ts=float(data.get("last_recalled_ts", 0.0)),
        )


class EpisodicMemoryStore:
    """In-memory ring store with Ebbinghaus decay and async SQLite flush queue."""

    def __init__(
        self,
        *,
        max_memories: int = 240,
        base_tau_sec: float = 3600.0 * 28.0,
        prune_threshold: float = 0.08,
    ):
        self.max_memories = max(20, int(max_memories))
        self.base_tau_sec = float(base_tau_sec)
        self.prune_threshold = float(prune_threshold)
        self.traces: List[EpisodicTrace] = []
        self._dirty_ids: List[EpisodicTrace] = []

    def record(
        self,
        *,
        timestamp: float,
        app_category: str,
        summary: str,
        mood: str,
        valence: float,
        arousal: float,
        salience: float,
        privacy_muted: bool = False,
    ) -> Optional[EpisodicTrace]:
        """Record a sanitized episodic trace; hard-blocked during privacy_muted/private_browsing."""
        cat = (app_category or "idle").strip().lower()
        if privacy_muted or cat == "private_browsing":
            return None

        clean_summary = scrub_pii((summary or "").strip())[:140]
        if not clean_summary:
            return None

        trace = EpisodicTrace(
            trace_id=uuid.uuid4().hex[:12],
            timestamp=float(timestamp),
            app_category=cat,
            summary=clean_summary,
            mood=str(mood or "attentive"),
            valence=_clamp(float(valence), -1.0, 1.0),
            arousal=_clamp(float(arousal), 0.0, 1.0),
            salience=_clamp(float(salience), 0.05, 1.0),
        )
        self.traces.append(trace)
        self._dirty_ids.append(trace)

        if len(self.traces) > self.max_memories:
            self.prune(timestamp)
        return trace

    def prune(self, now: float) -> int:
        """Drop decayed low-salience traces and cap total count by retention."""
        before = len(self.traces)
        kept: List[EpisodicTrace] = []
        for tr in self.traces:
            if tr.retention(now, self.base_tau_sec) >= self.prune_threshold:
                kept.append(tr)
        if len(kept) > self.max_memories:
            kept.sort(key=lambda t: t.retention(now, self.base_tau_sec), reverse=True)
            kept = kept[: self.max_memories]
        self.traces = kept
        return before - len(self.traces)

    def retrieve_relevant(
        self,
        now: float,
        *,
        app_category: str = "",
        mood: str = "",
        limit: int = 3,
        touch_recall: bool = True,
    ) -> List[EpisodicTrace]:
        """Return top retained episodic memories biased by current category and mood."""
        if not self.traces:
            return []
        cat = (app_category or "").strip().lower()
        m = (mood or "").strip().lower()
        scored = []
        for tr in self.traces:
            ret = tr.retention(now, self.base_tau_sec)
            if ret < self.prune_threshold:
                continue
            bonus = 1.0
            if cat and tr.app_category == cat:
                bonus += 0.55
            if m and tr.mood.lower() == m:
                bonus += 0.25
            scored.append((ret * bonus, tr))

        scored.sort(key=lambda item: item[0], reverse=True)
        chosen = [tr for _, tr in scored[: max(1, int(limit))]]
        if touch_recall:
            for tr in chosen:
                tr.recall_count += 1
                tr.last_recalled_ts = float(now)
        return chosen

    def pop_dirty(self) -> List[EpisodicTrace]:
        """Drain newly recorded traces for background SQLite persistence."""
        if not self._dirty_ids:
            return []
        batch = list(self._dirty_ids)
        self._dirty_ids.clear()
        return batch

    def summary_payload(self, now: float, limit: int = 3) -> Dict[str, Any]:
        """Compact JSON summary for GET /api/alife/state and Launcher BRAIN tab."""
        self.prune(now)
        top = self.retrieve_relevant(now, limit=limit, touch_recall=False)
        return {
            "count": len(self.traces),
            "items": [
                {
                    "summary": tr.summary,
                    "mood": tr.mood,
                    "category": tr.app_category,
                    "salience": round(tr.salience, 2),
                    "retention": round(tr.retention(now, self.base_tau_sec), 2),
                }
                for tr in top
            ],
        }

    @staticmethod
    def format_prompt_hint(traces: List[EpisodicTrace]) -> str:
        """Compact memory context tag appended only when SPEAK_PROACTIVE fires."""
        if not traces:
            return ""
        parts = [f"{tr.app_category}:{tr.mood}({tr.summary[:48]})" for tr in traces[:3]]
        return "[[MEMORY: " + " | ".join(parts) + "]]"

    def to_list(self) -> List[Dict[str, Any]]:
        return [t.to_dict() for t in self.traces]

    def load_list(self, items: List[Dict[str, Any]]) -> None:
        self.traces = [EpisodicTrace.from_dict(x) for x in items if isinstance(x, dict)]
        self._dirty_ids.clear()
