"""
core/alife/circadian.py — Two-Process Circadian & Sleep Regulation Engine
=========================================================================
Implements Borbely's Two-Process Model:
  - Process C: sinusoidal circadian pacemaker (melatonin & alertness) with
    bounded chronotype drift under sustained late-night coding.
  - Process S: homeostatic sleep pressure (adenosine) that accumulates during
    wakefulness/active PC sessions and clears exponentially during offline
    shutdowns (e.g., 10-hour overnight power-off).
"""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass
from typing import Any, Dict

from core.alife.genome import CircadianGenes, Genome


def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


@dataclass
class CircadianState:
    """Persistent circadian clock state."""

    adenosine_pressure: float = 0.15
    phase_drift_hours: float = 0.0
    consecutive_late_ticks: int = 0
    sleep_state: str = "awake"           # awake | drowsy | asleep | waking
    last_local_hour: float = 12.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "adenosine_pressure": round(self.adenosine_pressure, 6),
            "phase_drift_hours": round(self.phase_drift_hours, 6),
            "consecutive_late_ticks": int(self.consecutive_late_ticks),
            "sleep_state": self.sleep_state,
            "last_local_hour": round(self.last_local_hour, 4),
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "CircadianState":
        return CircadianState(
            adenosine_pressure=_clamp(float(data.get("adenosine_pressure", 0.15)), 0.0, 1.0),
            phase_drift_hours=_clamp(float(data.get("phase_drift_hours", 0.0)), -4.0, 4.0),
            consecutive_late_ticks=int(data.get("consecutive_late_ticks", 0)),
            sleep_state=str(data.get("sleep_state", "awake")),
            last_local_hour=float(data.get("last_local_hour", 12.0)),
        )


@dataclass(frozen=True)
class CircadianOutput:
    """Derived circadian signals fed to biochemistry & neural attention gate."""

    local_hour: float
    circadian_phase_rad: float
    melatonin_target: float
    adenosine_target: float
    alertness_multiplier: float
    is_quiet_hours: bool
    sleep_state: str
    speech_threshold_offset: float


class CircadianEngine:
    """CPU-only circadian oscillator and Process S sleep-debt regulator."""

    def __init__(self, genome: Genome, state: CircadianState | None = None):
        self.genome = genome
        self.genes: CircadianGenes = genome.circadian
        self.state = state or CircadianState()

    def _local_hour(self, timestamp: float) -> float:
        dt = datetime.datetime.fromtimestamp(timestamp)
        return dt.hour + (dt.minute / 60.0) + (dt.second / 3600.0)

    def _in_quiet_hours(self, hour: float) -> bool:
        start = (self.genes.quiet_start_hour + self.state.phase_drift_hours) % 24.0
        end = (self.genes.quiet_end_hour + self.state.phase_drift_hours) % 24.0
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end

    def step(
        self,
        timestamp: float,
        dt_sec: float,
        *,
        is_user_active: bool = True,
        is_offline_gap: bool = False,
    ) -> CircadianOutput:
        """Advance circadian rhythm and sleep pressure."""
        dt = max(0.0, float(dt_sec))
        hour = self._local_hour(timestamp)
        self.state.last_local_hour = hour

        # Process C: peak alertness around chronotype_phase_hours + phase_drift_hours
        effective_peak = (self.genes.chronotype_phase_hours + self.state.phase_drift_hours) % 24.0
        phase_rad = ((hour - effective_peak) / 24.0) * (2.0 * math.pi)
        # Cosine = +1 at peak alertness, -1 at circadian trough (~3:30 AM default)
        alert_curve = 0.5 * (1.0 + math.cos(phase_rad))
        melatonin_target = _clamp(
            0.08 + self.genes.melatonin_amplitude * (1.0 - alert_curve) ** 1.4,
            0.04,
            0.96,
        )

        is_quiet = self._in_quiet_hours(hour)

        # Gentle bounded chronotype adaptation when user codes late at night
        if is_user_active and not is_offline_gap and (0.5 <= hour <= 4.5):
            self.state.consecutive_late_ticks += 1
            if dt > 0:
                drift_step = self.genes.night_owl_adapt_rate * min(dt, 300.0) / 60.0
                self.state.phase_drift_hours = _clamp(
                    self.state.phase_drift_hours + drift_step,
                    -self.genes.max_phase_drift_hours,
                    self.genes.max_phase_drift_hours,
                )
        else:
            # Slow return toward natural chronotype during daytime/rest
            if dt > 0 and abs(self.state.phase_drift_hours) > 1e-4:
                relax = 1.0 - math.exp(-dt / (3600.0 * 18.0))
                self.state.phase_drift_hours *= (1.0 - relax)
            if not is_quiet:
                self.state.consecutive_late_ticks = 0

        # Process S: adenosine buildup while awake/active, exponential clearance while resting/offline
        if dt > 0:
            if is_offline_gap or (is_quiet and not is_user_active):
                alpha_clear = 1.0 - math.exp(-dt / max(60.0, self.genes.adenosine_clear_tau_sec))
                self.state.adenosine_pressure += (0.06 - self.state.adenosine_pressure) * alpha_clear
            else:
                rate_scale = 1.0 if is_user_active else 0.55
                alpha_build = 1.0 - math.exp(-(dt * rate_scale) / max(60.0, self.genes.adenosine_buildup_tau_sec))
                self.state.adenosine_pressure += (0.94 - self.state.adenosine_pressure) * alpha_build

        self.state.adenosine_pressure = _clamp(self.state.adenosine_pressure, 0.02, 0.98)

        # Derive discrete sleep state with soft hysteresis
        prev = self.state.sleep_state
        sleep_drive = 0.55 * melatonin_target + 0.45 * self.state.adenosine_pressure
        if is_offline_gap and dt >= 1800.0:
            # Waking up refreshed after a real shutdown (>= 30 min)
            self.state.sleep_state = "waking" if sleep_drive < 0.55 else "drowsy"
        elif is_quiet and not is_user_active and sleep_drive > 0.50:
            self.state.sleep_state = "asleep"
        elif sleep_drive > 0.68:
            self.state.sleep_state = "drowsy"
        elif prev == "asleep" and is_user_active:
            self.state.sleep_state = "waking"
        elif prev == "waking" and sleep_drive < 0.52:
            self.state.sleep_state = "awake"
        else:
            self.state.sleep_state = "awake" if sleep_drive < 0.62 else "drowsy"

        # Alertness multiplier modulates neural gain gently
        alertness = _clamp(0.45 + 0.65 * alert_curve - 0.30 * self.state.adenosine_pressure, 0.25, 1.15)

        # Extra speech threshold penalty during quiet hours so she respects focus/sleep
        threshold_offset = 0.0
        if is_quiet:
            threshold_offset += self.genes.quiet_threshold_penalty
        if self.state.sleep_state == "asleep":
            threshold_offset += 0.35
        elif self.state.sleep_state == "drowsy":
            threshold_offset += 0.10

        return CircadianOutput(
            local_hour=hour,
            circadian_phase_rad=phase_rad,
            melatonin_target=melatonin_target,
            adenosine_target=self.state.adenosine_pressure,
            alertness_multiplier=alertness,
            is_quiet_hours=is_quiet,
            sleep_state=self.state.sleep_state,
            speech_threshold_offset=threshold_offset,
        )
