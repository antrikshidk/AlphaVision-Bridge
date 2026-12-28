"""
core/alife/perception.py — Pure-CPU Sensory Transducer for AlphaVision A-Life
=============================================================================
Converts lightweight AlphaVision-Bridge telemetry (window tags, idle time,
face presence, fatigue cues, chat activity, and shutdown gaps) into a fixed
12-channel normalized SensoryVector in [0.0, 1.0].

Zero GPU / OpenCV / MediaPipe imports — safe to import anywhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _clamp01(x: float) -> float:
    if math.isnan(x) or math.isinf(x):
        return 0.0
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


SENSORY_CHANNELS = (
    "user_present",       # 0: face or recent input detected
    "user_active",        # 1: active desktop interaction (not idle)
    "idle_pressure",      # 2: normalized idle duration (saturating around 20 min)
    "novelty",            # 3: habituation-filtered context novelty
    "cognitive_load",     # 4: focus intensity (coding/study/physics/writing)
    "leisure_signal",     # 5: relaxed media/gaming/music signal
    "fatigue_cue",        # 6: eye-rub / yawn / late fatigue cue
    "social_ping",        # 7: recent direct user chat or response impulse
    "away_return",        # 8: just returned from AFK or shutdown
    "time_awake_session", # 9: normalized continuous session duration (~4h scale)
    "late_night_signal",  # 10: late-night active desk indicator (00:30-05:00)
    "shutdown_gap",       # 11: wake-up salience after >= 30 min offline gap
)

_HIGH_LOAD_TAGS = {"coding", "study", "physics", "reading", "terminal", "writing"}
_LEISURE_TAGS = {"youtube", "netflix", "anime", "music", "gaming", "social"}

# Strictly SFW app categories
APP_CATEGORIES = (
    "studying",
    "coding",
    "media_entertainment",
    "gaming",
    "idle",
    "private_browsing",
)

USER_TONES = (
    "focused",
    "warm",
    "playful",
    "stressed",
    "dismissive",
)

_PRIVATE_WINDOW_KEYWORDS = ("incognito", "inprivate", "private browsing", "private window", "tor browser")

_TAG_TO_APP_CATEGORY: Dict[str, str] = {
    "study": "studying",
    "physics": "studying",
    "reading": "studying",
    "writing": "studying",
    "coding": "coding",
    "terminal": "coding",
    "youtube": "media_entertainment",
    "netflix": "media_entertainment",
    "anime": "media_entertainment",
    "music": "media_entertainment",
    "browsing": "media_entertainment",
    "social": "media_entertainment",
    "gaming": "gaming",
    "idle": "idle",
    "misc": "idle",
}


def infer_app_category(activity_tag: str, active_window: str = "", idle_seconds: float = 0.0) -> str:
    """Infer a strictly SFW app_category from window title, tag, and idle duration."""
    win_low = (active_window or "").lower()
    if any(kw in win_low for kw in _PRIVATE_WINDOW_KEYWORDS):
        return "private_browsing"
    if idle_seconds >= 600.0:
        return "idle"
    tag = (activity_tag or "misc").strip().lower()
    return _TAG_TO_APP_CATEGORY.get(tag, "idle")


# Receptor impulse profiles per app category (SFW only)
_APP_CATEGORY_RECEPTORS: Dict[str, Dict[str, float]] = {
    "studying": {"serotonin": 0.04, "norepinephrine": 0.03, "boredom": -0.02},
    "coding": {"norepinephrine": 0.04, "curiosity": 0.01},
    "media_entertainment": {"curiosity": 0.05, "boredom": 0.04},
    "gaming": {"norepinephrine": 0.06, "dopamine": 0.03, "cortisol": 0.02},
    "idle": {"boredom": 0.04, "loneliness": 0.03},
    "private_browsing": {"curiosity": -0.15, "boredom": -0.05},  # Respect privacy quietly
}

_APP_CATEGORY_SPEAK_OFFSET: Dict[str, float] = {
    "studying": 0.14,              # Strongly lower interruption rate while studying
    "coding": 0.06,                # Respect deep coding flow gently
    "media_entertainment": -0.05,  # Good window for casual companion chatter
    "gaming": 0.08,                # Avoid breaking focus mid-match
    "idle": -0.04,
    "private_browsing": 1.00,      # Hard privacy mute (also enforced by privacy_muted flag)
}

# Receptor impulse profiles per inferred conversational tone
_USER_TONE_RECEPTORS: Dict[str, Dict[str, float]] = {
    "focused": {"serotonin": 0.05, "norepinephrine": 0.05},
    "warm": {"serotonin": 0.14, "dopamine": 0.12, "cortisol": -0.10, "loneliness": -0.12},
    "playful": {"dopamine": 0.14, "curiosity": 0.12, "boredom": -0.10},
    "stressed": {"cortisol": 0.18, "serotonin": -0.08, "norepinephrine": 0.06},
    "dismissive": {"cortisol": 0.28, "dopamine": -0.14, "serotonin": -0.12, "curiosity": -0.12},
}

_USER_TONE_SPEAK_OFFSET: Dict[str, float] = {
    "focused": 0.08,
    "warm": -0.05,
    "playful": -0.06,
    "stressed": 0.12,
    "dismissive": 0.18,
}


@dataclass(frozen=True)
class TelemetryEvent:
    """Lightweight input snapshot decoupled from OpenCV/Win32."""

    activity_tag: str = "misc"
    idle_seconds: float = 0.0
    face_present: bool = True
    fatigue_cue: bool = False
    user_chatted: bool = False
    is_late_night: bool = False
    offline_gap_sec: float = 0.0
    active_window: str = ""
    app_category: str = ""      # Optional explicit SFW category
    user_tone: str = ""         # Optional: focused | warm | playful | stressed | dismissive
    extra: Dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def from_bridge_snapshot(
        snapshot: Any,
        *,
        user_chatted: bool = False,
        offline_gap_sec: float = 0.0,
        app_category: str = "",
        user_tone: str = "",
    ) -> "TelemetryEvent":
        """Adapt a core/engine/perception.py PerceptionSnapshot without importing it."""
        if isinstance(snapshot, dict):
            tag = str(snapshot.get("activity_tag", "misc"))
            idle = float(snapshot.get("idle_seconds", 0.0))
            face = bool(snapshot.get("face_present", True))
            fatigue = bool(snapshot.get("fatigue_cue", False))
            late = bool(snapshot.get("is_late_night", False))
            win = str(snapshot.get("active_window", ""))
            cat = app_category or str(snapshot.get("app_category", ""))
            tone = user_tone or str(snapshot.get("user_tone", ""))
        else:
            tag = str(getattr(snapshot, "activity_tag", "misc"))
            idle = float(getattr(snapshot, "idle_seconds", 0.0))
            face = bool(getattr(snapshot, "face_present", True))
            fatigue = bool(getattr(snapshot, "fatigue_cue", False))
            late = bool(getattr(snapshot, "is_late_night", False))
            win = str(getattr(snapshot, "active_window", ""))
            cat = app_category or str(getattr(snapshot, "app_category", ""))
            tone = user_tone or str(getattr(snapshot, "user_tone", ""))
        return TelemetryEvent(
            activity_tag=tag,
            idle_seconds=idle,
            face_present=face,
            fatigue_cue=fatigue,
            user_chatted=user_chatted,
            is_late_night=late,
            offline_gap_sec=offline_gap_sec,
            active_window=win,
            app_category=cat,
            user_tone=tone,
        )


@dataclass(frozen=True)
class SensoryVector:
    """Normalized 12-channel sensory frame plus event & SFW context classification."""

    values: List[float]
    delta_event: str
    activity_tag: str
    is_user_present: bool
    is_user_active: bool
    novelty: float
    cognitive_load: float
    app_category: str = "idle"
    user_tone: str = ""
    privacy_muted: bool = False
    receptor_impulses: Dict[str, float] = field(default_factory=dict)
    context_speak_offset: float = 0.0
    refractory_backoff_mult: float = 1.0


class PerceptionTransducer:
    """Stateful CPU-only sensory encoder with habituation and AFK transition tracking."""

    def __init__(self) -> None:
        self.last_activity_tag: str = "misc"
        self.tag_dwell_sec: float = 0.0
        self.habituation: float = 0.0
        self.was_away: bool = False
        self.away_duration_sec: float = 0.0
        self.session_duration_sec: float = 0.0
        self.social_ping_trace: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "last_activity_tag": self.last_activity_tag,
            "tag_dwell_sec": round(self.tag_dwell_sec, 3),
            "habituation": round(self.habituation, 6),
            "was_away": self.was_away,
            "away_duration_sec": round(self.away_duration_sec, 3),
            "session_duration_sec": round(self.session_duration_sec, 3),
            "social_ping_trace": round(self.social_ping_trace, 6),
        }

    def load_dict(self, data: Dict[str, Any]) -> None:
        self.last_activity_tag = str(data.get("last_activity_tag", "misc"))
        self.tag_dwell_sec = float(data.get("tag_dwell_sec", 0.0))
        self.habituation = _clamp01(float(data.get("habituation", 0.0)))
        self.was_away = bool(data.get("was_away", False))
        self.away_duration_sec = float(data.get("away_duration_sec", 0.0))
        self.session_duration_sec = float(data.get("session_duration_sec", 0.0))
        self.social_ping_trace = _clamp01(float(data.get("social_ping_trace", 0.0)))

    def encode(self, event: TelemetryEvent, dt_sec: float) -> SensoryVector:
        dt = max(0.0, float(dt_sec))
        tag = (event.activity_tag or "misc").strip().lower()
        idle = max(0.0, float(event.idle_seconds))

        is_present = bool(event.face_present or idle < 180.0)
        is_active = bool(idle < 240.0 and is_present)
        is_offline_gap = event.offline_gap_sec >= 1800.0

        # Track offline / AFK transitions
        away_return = 0.0
        delta_event = "none"
        if is_offline_gap:
            self.session_duration_sec = 0.0
            self.away_duration_sec = 0.0
            self.was_away = False
            self.habituation *= 0.2
            away_return = _clamp01(event.offline_gap_sec / (3600.0 * 4.0))
            delta_event = "shutdown_gap"
        elif not is_present or idle >= 600.0:
            self.was_away = True
            self.away_duration_sec += dt
            if idle >= 900.0 and event.face_present:
                delta_event = "long_idle"
        else:
            if self.was_away:
                away_min = self.away_duration_sec / 60.0
                away_return = _clamp01(away_min / 30.0)
                delta_event = "returned_long" if away_min >= 15.0 else "returned_short"
                self.was_away = False
                self.away_duration_sec = 0.0
                self.habituation *= 0.35
            self.session_duration_sec += dt

        # Novelty & habituation filter
        tag_changed = (tag != self.last_activity_tag) and not is_offline_gap
        if tag_changed:
            raw_novelty = 0.85
            self.tag_dwell_sec = 0.0
            self.habituation = max(0.0, self.habituation - 0.55)
            if delta_event == "none":
                delta_event = "context_switch"
        else:
            self.tag_dwell_sec += dt
            # Exponential habituation over ~25 minutes in the same app
            hab_alpha = 1.0 - math.exp(-dt / 1500.0)
            self.habituation = _clamp01(self.habituation + (0.95 - self.habituation) * hab_alpha)
            raw_novelty = 0.25 if is_active else 0.05

        novelty = _clamp01(raw_novelty * (1.0 - 0.80 * self.habituation) + 0.35 * away_return)
        self.last_activity_tag = tag

        # Social ping trace decays smoothly over ~3 minutes
        if self.social_ping_trace > 0.0 and dt > 0.0:
            self.social_ping_trace *= math.exp(-dt / 180.0)
        if event.user_chatted:
            self.social_ping_trace = 1.0
            delta_event = "user_chat"

        if event.fatigue_cue and delta_event == "none":
            delta_event = "fatigue_cue"
        elif event.is_late_night and is_active and tag in _HIGH_LOAD_TAGS and delta_event == "none":
            delta_event = "late_night_focus"

        cognitive_load = 0.85 if tag in _HIGH_LOAD_TAGS and is_active else (0.35 if tag == "browsing" and is_active else 0.10)
        leisure = 0.80 if tag in _LEISURE_TAGS and is_active else 0.05
        idle_pressure = _clamp01(1.0 - math.exp(-idle / 900.0))
        session_norm = _clamp01(self.session_duration_sec / (3600.0 * 4.0))
        shutdown_norm = _clamp01(event.offline_gap_sec / (3600.0 * 8.0)) if is_offline_gap else 0.0

        values = [
            1.0 if is_present else 0.0,
            1.0 if is_active else 0.0,
            idle_pressure,
            novelty,
            _clamp01(cognitive_load),
            _clamp01(leisure),
            1.0 if event.fatigue_cue else 0.0,
            _clamp01(self.social_ping_trace),
            _clamp01(away_return),
            session_norm,
            1.0 if (event.is_late_night and is_active) else 0.0,
            shutdown_norm,
        ]

        # Resolve SFW app_category & privacy gate
        raw_cat = (event.app_category or "").strip().lower()
        app_category = raw_cat if raw_cat in APP_CATEGORIES else infer_app_category(tag, event.active_window, idle)
        privacy_muted = (app_category == "private_browsing")

        raw_tone = (event.user_tone or "").strip().lower()
        user_tone = raw_tone if raw_tone in USER_TONES else ""

        # Scale per-tick app impulses smoothly by dt (reference 60s tick) so ticks stay rate-invariant
        dt_scale = min(1.0, max(0.05, dt / 60.0))
        receptor_impulses: Dict[str, float] = {}
        for chem, val in _APP_CATEGORY_RECEPTORS.get(app_category, {}).items():
            receptor_impulses[chem] = receptor_impulses.get(chem, 0.0) + val * dt_scale
        if user_tone:
            for chem, val in _USER_TONE_RECEPTORS.get(user_tone, {}).items():
                receptor_impulses[chem] = receptor_impulses.get(chem, 0.0) + val

        context_speak_offset = _APP_CATEGORY_SPEAK_OFFSET.get(app_category, 0.0) + _USER_TONE_SPEAK_OFFSET.get(user_tone, 0.0)
        # Slower refractory decay (stronger backoff) when user is stressed or dismissive
        refractory_backoff_mult = 1.6 if user_tone == "dismissive" else (1.3 if user_tone == "stressed" else 1.0)

        if privacy_muted:
            novelty = 0.0
            delta_event = "privacy_mute"

        return SensoryVector(
            values=values,
            delta_event=delta_event,
            activity_tag=tag,
            is_user_present=is_present,
            is_user_active=is_active,
            novelty=novelty,
            cognitive_load=cognitive_load,
            app_category=app_category,
            user_tone=user_tone,
            privacy_muted=privacy_muted,
            receptor_impulses=receptor_impulses,
            context_speak_offset=context_speak_offset,
            refractory_backoff_mult=refractory_backoff_mult,
        )
