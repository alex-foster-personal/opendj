"""Pure engagement, mode, and alignment decisions for the B2B Link relay."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from apps.ableton_link.carabiner import CarabinerUnavailable
from apps.ableton_link.link_clock import DEFAULT_QUANTUM
from apps.b2b_sync.link_relay_config import CFG, ENGAGE_VERDICTS, HOLD_VERDICTS, Mode, Sync, WriteOutcome


# ---------------------------------------------------------------- pure decisions


def next_engaged(
    engaged: bool, *, paired: bool, joined: bool, peers: int | None, verdict: str | None
) -> tuple[bool, str]:
    """Engage on ``multicast_blocked``; stand down the moment Link sees a peer, or on any verdict
    that says Link is fine or off; hold through a lost path or an unmeasured probe."""
    if not paired:
        return False, "not paired"
    if not joined:
        return False, "Link is not joined on this laptop"
    if peers is not None and peers > 0:
        return False, f"Link sees {peers} peer(s): Link carries tempo and timeline, the relay stands down"
    if verdict in ENGAGE_VERDICTS:
        return True, "the network blocks Link multicast: the relay carries tempo and timeline"
    if engaged and verdict in HOLD_VERDICTS:
        return True, f"holding through '{verdict}' (a lost path holds the tempo)"
    return False, f"Link verdict is '{verdict}', not multicast_blocked"


def relay_mode(engaged: bool, role: str, peer_role: str | None) -> Mode:
    if not engaged:
        return "idle"
    if role == "on_air":
        return "clash" if peer_role == "on_air" else "lead"
    if peer_role == "on_air":
        return "follow"
    return "no_on_air"


@dataclass(frozen=True)
class Timeline:
    bpm: float
    #: Link time (us) of session beat 0, in its own clock.
    start_us: float


@dataclass(frozen=True)
class AlignPlan:
    #: The tempo this laptop's session should run, in its own clock.
    target_bpm: float
    set_bpm: bool
    #: Signed bar-phase error, ms (local minus leader); within half a quantum.
    phase_error_ms: float
    #: ``force-beat-at-time`` this beat at ``at_us``, or None inside the deadband.
    force_beat: float | None
    at_us: float


def _wrap(value: float, quantum: float) -> float:
    """Into [-quantum/2, quantum/2)."""
    return (value + quantum / 2.0) % quantum - quantum / 2.0


def plan_alignment(
    local: Timeline,
    leader: Timeline,
    offset_us: float,
    skew_ppm: float,
    now_us: float,
    quantum: float = DEFAULT_QUANTUM,
) -> AlignPlan:
    """Map the leader's timeline (in ITS clock: ``offset_us`` = leader time minus ours) onto ours.

    Tempo is converted through the skew (beats per leader us times leader us per our us); the bar
    phase compares the two beats at ``now_us`` modulo the quantum, never raw beat counts."""
    for name, value in (("local bpm", local.bpm), ("leader bpm", leader.bpm)):
        if not (math.isfinite(value) and value > 0):
            raise ValueError(f"{name} must be positive, got {value}")
    target_bpm = leader.bpm * (1.0 + skew_ppm * 1e-6)
    leader_beat = (now_us + offset_us - leader.start_us) * leader.bpm / 60e6
    local_beat = (now_us - local.start_us) * local.bpm / 60e6
    error_beats = _wrap(local_beat - leader_beat, quantum)
    error_ms = error_beats * 60_000.0 / local.bpm
    force = local_beat - error_beats if abs(error_ms) > CFG.DEADBAND_MS else None
    return AlignPlan(
        target_bpm=target_bpm,
        set_bpm=abs(local.bpm - target_bpm) > CFG.BPM_EPS,
        phase_error_ms=error_ms,
        force_beat=force,
        at_us=now_us,
    )


def _classify_carabiner_failure(exc: CarabinerUnavailable) -> WriteOutcome:
    if "did not answer" in str(exc):
        return "timeout"
    return "rejected"


def sync_state(
    *,
    mode: Mode,
    estimate_ready: bool,
    leader_fresh: bool,
    phase_error_ms: float | None,
    last_write_outcome: WriteOutcome | None = None,
) -> Sync:
    if mode != "follow":
        return "none"
    if not leader_fresh:
        return "holding"
    if last_write_outcome in ("rejected", "timeout", "refused"):
        return "locking"
    if not estimate_ready or phase_error_ms is None:
        return "locking"
    return "locked" if abs(phase_error_ms) <= CFG.LOCKED_MS else "drifting"
