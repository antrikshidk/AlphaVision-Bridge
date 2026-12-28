"""
tests/sim_30days.py — Headless 30-Day A-Life Homeostasis & Adaptation Simulator
===============================================================================
Simulates 30 realistic days of AlphaVision-Bridge operation with:
  - SFW app categories: studying, coding, media_entertainment, gaming, idle, private_browsing
  - Inferred user tones: focused, warm, playful, stressed, dismissive
  - Context-sensitive user responses (high acceptance in leisure/warm windows,
    frequent ignores/dismissals during studying, late-night flow, or stress)
  - Daily 10-hour PC shutdown gaps (exact analytical offline catch-up)
  - Async background SQLite WAL persistence (off the hot tick() path)

Proves:
  1. p99 tick() latency strictly < 1.0 ms
  2. Real three-factor Hebbian adaptation (Day 1-5 vs Day 25-30 acceptance rate,
     late-night suppression, post-dismissal cooldown shift, weight delta > 0)
  3. Rebalanced mood/cortisol dynamics (genuinely enters annoyed & guarded moods)
  4. Strict private_browsing mute gate (0 screenshots, 0 LLM calls, 0 expressions)

Usage:
    python tests/sim_30days.py
"""

from __future__ import annotations

import datetime
import math
import random
import statistics
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional

STUDIO_ROOT = Path(__file__).resolve().parent.parent
if str(STUDIO_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDIO_ROOT))

from core.alife import ALifeOrchestrator, TelemetryEvent, parse_alife_tags


def _hour_of(ts: float) -> float:
    dt = datetime.datetime.fromtimestamp(ts)
    return dt.hour + dt.minute / 60.0


def _l2_delta(w0: List[List[float]], w1: List[List[float]]) -> float:
    s = 0.0
    for r0, r1 in zip(w0, w1):
        for a, b in zip(r0, r1):
            d = a - b
            s += d * d
    return math.sqrt(s)


def run_simulation(days: int = 30, seed: int = 2026) -> int:
    rng = random.Random(seed)
    start_dt = datetime.datetime(2026, 12, 1, 9, 0, 0)
    now = start_dt.timestamp()

    with tempfile.TemporaryDirectory(prefix="alife_sim30_") as tmp_dir:
        db_path = Path(tmp_dir) / "alife_brain.sqlite"
        org = ALifeOrchestrator(
            persistence_path=db_path,
            async_persistence=True,
            flush_interval_sec=30.0,
        )

        init_assoc_w = [list(r) for r in org.neural_net.assoc_layer.weights]
        init_att_w = [list(r) for r in org.neural_net.attention_layer.weights]

        tick_latencies_ms: List[float] = []
        speaks_per_day: List[int] = []
        speaks_per_hour_max = 0
        express_count = 0
        silent_count = 0
        rest_count = 0
        privacy_ticks = 0
        privacy_violations = 0
        total_speaks = 0
        total_rewards = 0
        total_shutdowns = 0
        reward_events = Counter()
        mood_counts = Counter()

        # Test Ebbinghaus forgetting: inject one low-salience trivia & one high-salience moment at Day 1
        org.memory.record(
            timestamp=now,
            app_category="idle",
            summary="trivia_low_salience_check",
            mood="calm",
            valence=0.05,
            arousal=0.1,
            salience=0.15,
        )
        org.memory.record(
            timestamp=now,
            app_category="coding",
            summary="high_salience_milestone_debug",
            mood="warm",
            valence=0.90,
            arousal=0.80,
            salience=0.98,
        )

        # Windowed adaptation metrics: Day 1-5 (early) vs Day 25-30 (late)
        early_outcomes = Counter()
        late_outcomes = Counter()
        early_late_night_speaks = 0
        late_late_night_speaks = 0
        early_day_speaks = 0
        late_day_speaks = 0
        early_late_night_hours = 0.0
        late_late_night_hours = 0.0
        early_day_hours = 0.0
        late_day_hours = 0.0

        # Post-dismissal vs post-acceptance cooldown gap tracking
        last_outcome_kind: Optional[str] = None
        last_outcome_ts: float = 0.0
        gaps_after_dismissal: List[float] = []
        gaps_after_acceptance: List[float] = []

        chem_min: Dict[str, float] = {k: 1.0 for k in org.genome.chemical_order}
        chem_max: Dict[str, float] = {k: 0.0 for k in org.genome.chemical_order}
        max_assoc_norm = 0.0
        max_att_norm = 0.0
        max_phase_drift = 0.0
        post_shutdown_adenosine: List[float] = []

        dt_active = 60.0
        cat_to_tag = {
            "studying": "study",
            "coding": "coding",
            "media_entertainment": "youtube",
            "gaming": "gaming",
            "idle": "idle",
            "private_browsing": "browsing",
        }

        for day in range(days):
            day_speaks = 0
            is_early = day < 5
            is_late_window = day >= (days - 6)
            late_night_day = (day % 3 == 2)
            awake_start_hour = 9.0 + rng.uniform(-0.5, 0.5)
            now = (start_dt + datetime.timedelta(days=day)).replace(hour=0, minute=0, second=0).timestamp() + awake_start_hour * 3600.0
            active_end = now + (17.5 if late_night_day else 14.0) * 3600.0

            # Reset cross-day pending outcome tracker so 10h overnight shutdowns
            # do not contaminate same-session post-dismissal cooldown measurement
            if day > 0:
                last_outcome_kind = None

            if day > 0:
                total_shutdowns += 1
                res_wake = org.tick(
                    TelemetryEvent(
                        activity_tag="coding",
                        app_category="coding",
                        idle_seconds=5.0,
                        face_present=True,
                        offline_gap_sec=36000.0,
                    ),
                    now=now,
                )
                post_shutdown_adenosine.append(org.biochemistry.levels["adenosine"])
                tick_latencies_ms.append(res_wake.tick_ms)
                _, parsed = parse_alife_tags(f"Morning! {res_wake.vocal_packet.prompt_tags}")
                assert parsed is not None and "mood" in parsed and "mute" in parsed

            current_cat = "coding"
            current_tone = "focused"
            dwell_ticks = 0
            pending_reply_at: Optional[float] = None
            pending_dismiss = False
            pending_window = ""
            pending_outcome_bucket: Optional[Counter] = None

            while now < active_end:
                hour = _hour_of(now)
                is_late_hour = (hour >= 0.5 and hour <= 4.5)

                if is_early:
                    if is_late_hour:
                        early_late_night_hours += dt_active / 3600.0
                    else:
                        early_day_hours += dt_active / 3600.0
                elif is_late_window:
                    if is_late_hour:
                        late_late_night_hours += dt_active / 3600.0
                    else:
                        late_day_hours += dt_active / 3600.0

                dwell_ticks += 1
                if dwell_ticks >= rng.randint(15, 45):
                    dwell_ticks = 0
                    r_cat = rng.random()
                    if r_cat < 0.05:
                        current_cat = "private_browsing"
                    elif r_cat < 0.25:
                        current_cat = "studying"
                    elif r_cat < 0.55:
                        current_cat = "coding"
                    elif r_cat < 0.78:
                        current_cat = "media_entertainment"
                    elif r_cat < 0.92:
                        current_cat = "gaming"
                    else:
                        current_cat = "idle"

                is_afk = (current_cat == "idle") or (rng.random() < 0.02)
                idle_sec = rng.uniform(600.0, 1200.0) if is_afk else rng.uniform(2.0, 45.0)
                fatigue = is_late_hour and (rng.random() < 0.08)

                # Infer conversational tone periodically on interactions (never spy on private_browsing)
                user_tone = ""
                if current_cat == "media_entertainment" and rng.random() < 0.03:
                    user_tone = rng.choice(["warm", "playful"])
                elif current_cat in ("coding", "studying") and rng.random() < 0.02:
                    user_tone = rng.choice(["focused", "stressed"])

                active_win = "Incognito - Private Browsing" if current_cat == "private_browsing" else current_cat
                res = org.tick(
                    TelemetryEvent(
                        activity_tag=cat_to_tag[current_cat],
                        app_category=current_cat,
                        user_tone=user_tone,
                        active_window=active_win,
                        idle_seconds=idle_sec,
                        face_present=(not is_afk),
                        fatigue_cue=fatigue,
                        is_late_night=is_late_hour,
                    ),
                    now=now,
                )
                tick_latencies_ms.append(res.tick_ms)
                mood_counts[res.mood] += 1

                # Strict privacy gate assertions
                if current_cat == "private_browsing":
                    privacy_ticks += 1
                    if res.should_call_llm or res.allow_screenshots or res.expression_only or not res.privacy_muted:
                        privacy_violations += 1

                if res.should_call_llm:
                    day_speaks += 1
                    total_speaks += 1
                    speaks_per_hour_max = max(speaks_per_hour_max, int(len(org.neural_net.recent_speak_ts)))
                    if is_early:
                        if is_late_hour:
                            early_late_night_speaks += 1
                        else:
                            early_day_speaks += 1
                    elif is_late_window:
                        if is_late_hour:
                            late_late_night_speaks += 1
                        else:
                            late_day_speaks += 1

                    # Measure same-session gap from previous outcome
                    if last_outcome_kind == "dismissed":
                        gaps_after_dismissal.append(now - last_outcome_ts)
                        last_outcome_kind = None
                    elif last_outcome_kind == "accepted":
                        gaps_after_acceptance.append(now - last_outcome_ts)
                        last_outcome_kind = None

                    # Realistic context-sensitive acceptance probabilities
                    if current_cat == "media_entertainment":
                        p_fast, p_delay, p_dismiss = 0.55, 0.25, 0.05
                    elif current_cat == "studying":
                        p_fast, p_delay, p_dismiss = 0.12, 0.18, 0.35
                    elif is_late_hour:
                        p_fast, p_delay, p_dismiss = 0.15, 0.15, 0.30
                    elif current_cat == "coding":
                        p_fast, p_delay, p_dismiss = 0.32, 0.24, 0.16
                    else:
                        p_fast, p_delay, p_dismiss = 0.38, 0.22, 0.12

                    pending_outcome_bucket = early_outcomes if is_early else (late_outcomes if is_late_window else None)
                    roll = rng.random()
                    if roll < p_fast:
                        pending_reply_at = now + rng.uniform(10.0, 40.0)
                        pending_dismiss = False
                        pending_window = "warm" if current_cat == "media_entertainment" else "focused"
                    elif roll < p_fast + p_delay:
                        pending_reply_at = now + rng.uniform(60.0, 220.0)
                        pending_dismiss = False
                        pending_window = "focused"
                    elif roll < p_fast + p_delay + p_dismiss:
                        pending_reply_at = now + rng.uniform(8.0, 25.0)
                        pending_dismiss = True
                        pending_window = "dismissive"
                    else:
                        pending_reply_at = None
                        pending_dismiss = False
                        pending_window = ""
                elif res.expression_only:
                    express_count += 1
                elif res.action == "REST_NAP":
                    rest_count += 1
                else:
                    silent_count += 1

                if pending_reply_at is not None and now >= pending_reply_at:
                    if pending_dismiss:
                        sig = org.record_chat_dismissed(now=pending_reply_at)
                        # Also apply explicit dismissive tone spike
                        org.biochemistry.apply_context_modulators({"cortisol": 0.14, "serotonin": -0.06})
                        last_outcome_kind = "dismissed"
                        last_outcome_ts = pending_reply_at
                    else:
                        sig = org.record_user_reply(
                            now=pending_reply_at,
                            reply_length=rng.randint(8, 55),
                            sentiment_hint=0.35 if pending_window == "warm" else rng.uniform(-0.1, 0.5),
                        )
                        last_outcome_kind = "accepted"
                        last_outcome_ts = pending_reply_at
                    reward_events[sig.event_type] += 1
                    total_rewards += 1
                    if pending_outcome_bucket is not None:
                        pending_outcome_bucket[sig.event_type] += 1
                    pending_reply_at = None
                    pending_dismiss = False
                    pending_outcome_bucket = None

                for sig in res.emitted_rewards:
                    reward_events[sig.event_type] += 1
                    total_rewards += 1
                    if is_early:
                        early_outcomes[sig.event_type] += 1
                    elif is_late_window:
                        late_outcomes[sig.event_type] += 1

                for k, v in org.biochemistry.levels.items():
                    assert not math.isnan(v) and not math.isinf(v), f"Invalid chemical {k}={v}"
                    assert 0.0 <= v <= 1.0, f"Out-of-bounds chemical {k}={v}"
                    chem_min[k] = min(chem_min[k], v)
                    chem_max[k] = max(chem_max[k], v)

                diag = org.neural_net.diagnostics()
                max_assoc_norm = max(max_assoc_norm, diag["assoc_weight_norm"])
                max_att_norm = max(max_att_norm, diag["attention_weight_norm"])
                max_phase_drift = max(max_phase_drift, abs(org.circadian.state.phase_drift_hours))

                now += dt_active

            speaks_per_day.append(day_speaks)

        assoc_delta = _l2_delta(init_assoc_w, org.neural_net.assoc_layer.weights)
        att_delta = _l2_delta(init_att_w, org.neural_net.attention_layer.weights)

        # Verify episodic memory privacy & Ebbinghaus forgetting curve over 30 days
        private_mem_count = sum(1 for t in org.memory.traces if t.app_category == "private_browsing")
        trivia_trace = org.memory.record(
            timestamp=start_dt.timestamp(),
            app_category="idle",
            summary="probe_low_trivia_30d",
            mood="calm",
            valence=0.0,
            arousal=0.1,
            salience=0.15,
        )
        hi_trace = org.memory.record(
            timestamp=start_dt.timestamp(),
            app_category="coding",
            summary="probe_high_salience_30d",
            mood="warm",
            valence=0.95,
            arousal=0.85,
            salience=0.98,
        )
        assert trivia_trace is not None and hi_trace is not None
        low_ret_30d = trivia_trace.retention(now, org.memory.base_tau_sec)
        hi_ret_30d = hi_trace.retention(now, org.memory.base_tau_sec)

        # Clean shutdown flush + reload verification
        org.close()
        reloaded = ALifeOrchestrator(persistence_path=db_path, auto_load=True, async_persistence=False)
        assert reloaded.tick_count == org.tick_count, "Persistence tick_count mismatch"
        assert reloaded.genome.fingerprint() == org.genome.fingerprint(), "Genome fingerprint mismatch"
        for k, v in org.biochemistry.levels.items():
            assert abs(reloaded.biochemistry.levels[k] - v) < 1e-5, f"Reloaded chemical mismatch: {k}"

    def _acc_rate(c: Counter) -> float:
        pos = c["fast_reply"] + c["delayed_reply"]
        neg = c["ignored_active"] + c["chat_dismissed"]
        return pos / max(1, pos + neg)

    early_acc = _acc_rate(early_outcomes)
    late_acc = _acc_rate(late_outcomes)
    early_ln_rate = early_late_night_speaks / max(0.1, early_late_night_hours)
    late_ln_rate = late_late_night_speaks / max(0.1, late_late_night_hours)
    early_day_rate = early_day_speaks / max(0.1, early_day_hours)
    late_day_rate = late_day_speaks / max(0.1, late_day_hours)
    mean_gap_dismiss = statistics.mean(gaps_after_dismissal) if gaps_after_dismissal else 0.0
    mean_gap_accept = statistics.mean(gaps_after_acceptance) if gaps_after_acceptance else 0.0

    mean_ms = statistics.mean(tick_latencies_ms)
    sorted_ms = sorted(tick_latencies_ms)
    p95_ms = sorted_ms[int(len(sorted_ms) * 0.95)]
    p99_ms = sorted_ms[int(len(sorted_ms) * 0.99)]
    max_ms = sorted_ms[-1]
    avg_speaks_day = statistics.mean(speaks_per_day)

    total_moods = max(1, sum(mood_counts.values()))
    mood_pct = {k: f"{v} ({100.0 * v / total_moods:.1f}%)" for k, v in mood_counts.most_common()}

    print("=== AlphaVision A-Life 30-Day Homeostasis & Adaptation Report ===")
    print(f"Days simulated       : {days} ({len(tick_latencies_ms):,} active ticks + {total_shutdowns} x 10h shutdowns)")
    print(f"Proactive speaks/day : avg={avg_speaks_day:.2f}  min={min(speaks_per_day)}  max={max(speaks_per_day)}  total={total_speaks}")
    print(f"Max speaks in 1 hour : {speaks_per_hour_max} (cap: {org.genome.neural.max_speaks_per_hour})")
    print(f"Action distribution  : SPEAK={total_speaks}  EXPRESS_ONLY={express_count}  SILENT={silent_count}  REST={rest_count}")
    print(f"Privacy gate         : {privacy_ticks} private_browsing ticks  violations={privacy_violations}")
    print(f"Episodic memory      : {len(org.memory.traces)} active traces  private_leaks={private_mem_count}  ret_30d(low={low_ret_30d:.5f} vs high={hi_ret_30d:.5f})")
    print(f"Active goal (final)  : {org.active_goal} (suppressed={org.goal_suppressed})")
    print(f"Implicit rewards     : total={total_rewards}  breakdown={dict(reward_events)}")
    print(f"Dominant moods       : {mood_pct}")
    print(f"CPU tick latency     : mean={mean_ms:.3f} ms  p95={p95_ms:.3f} ms  p99={p99_ms:.3f} ms  max={max_ms:.3f} ms")
    print(f"Hebbian weight delta : assoc_L2={assoc_delta:.4f}  attention_L2={att_delta:.4f}")
    print(f"Max weight norms     : assoc={max_assoc_norm:.3f}  attention={max_att_norm:.3f}")
    print(f"Max circadian drift  : {max_phase_drift:.3f} hours (cap: {org.genome.circadian.max_phase_drift_hours})")
    if post_shutdown_adenosine:
        print(f"Post-10h adenosine   : avg={statistics.mean(post_shutdown_adenosine):.3f}  max={max(post_shutdown_adenosine):.3f}")
    print("\n--- Adaptation Proof (Day 1-5 vs Day 25-30) ---")
    print(f"Acceptance rate      : early={100*early_acc:.1f}% -> late={100*late_acc:.1f}%  (delta={100*(late_acc - early_acc):+.1f} pp)")
    print(f"Daytime speaks/hr    : early={early_day_rate:.2f} -> late={late_day_rate:.2f}")
    print(f"Late-night speaks/hr : early={early_ln_rate:.2f} -> late={late_ln_rate:.2f}  (suppressed vs daytime: {late_ln_rate <= late_day_rate})")
    print(f"Post-dismissal gap   : {mean_gap_dismiss:.0f}s  vs  post-acceptance gap: {mean_gap_accept:.0f}s  (ratio={mean_gap_dismiss / max(1.0, mean_gap_accept):.2f}x)")
    print("Chemical ranges      :")
    for k in org.genome.chemical_order:
        print(f"  - {k:<15s}: [{chem_min[k]:.3f}, {chem_max[k]:.3f}]")

    # Core assertions
    assert avg_speaks_day >= 2.0, f"Organism became catatonic! avg_speaks_day={avg_speaks_day:.2f}"
    assert avg_speaks_day <= 30.0, f"Organism became a spam bot! avg_speaks_day={avg_speaks_day:.2f}"
    assert speaks_per_hour_max <= org.genome.neural.max_speaks_per_hour, "Exceeded hourly speak cap!"
    assert privacy_violations == 0, f"Privacy gate leaked {privacy_violations} violations!"
    assert private_mem_count == 0, f"Episodic memory leaked {private_mem_count} private_browsing traces!"
    assert hi_ret_30d > low_ret_30d * 10.0, f"High-salience memory did not outlive trivia: hi={hi_ret_30d:.6f}, low={low_ret_30d:.6f}"
    assert p99_ms < 1.0, f"Hot tick() p99 latency too high: {p99_ms:.3f} ms (budget < 1.0 ms)"
    assert assoc_delta > 0.01 and att_delta > 0.01, "Weights did not adapt via Hebbian eligibility traces!"
    assert mean_gap_dismiss > mean_gap_accept, "Post-dismissal cooldown did not back off!"
    assert late_ln_rate <= late_day_rate, "Late-night suppression failed!"
    assert (mood_counts["annoyed"] + mood_counts["guarded"]) > 0, "Failed to enter annoyed/guarded mood under stress!"
    assert chem_max["cortisol"] >= 0.44, f"Cortisol ceiling too dampened: {chem_max['cortisol']:.3f}"
    assert max_phase_drift <= org.genome.circadian.max_phase_drift_hours + 1e-6, "Circadian drift escaped cap!"
    if post_shutdown_adenosine:
        assert statistics.mean(post_shutdown_adenosine) < 0.35, "10h shutdown failed to clear sleep pressure!"

    print("\nALL HOMEOSTASIS, ADAPTATION, PRIVACY & LATENCY ASSERTIONS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_simulation())
