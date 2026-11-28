"""What the room hears: one summary of the page mirror an agent can trust.

OJ said "running smoothly" over silence because it answered from deck flags.
This module answers from the page's own master output level over the last
couple of seconds, and adds what the deck flags lack: each deck's duration,
remaining time and whether the track has ended, whether its stems are loaded,
and whether Auto DJ's next transition is armed.

``summarize_room`` is pure (mirror plus level window in, plain dict out), so
the HTTP route, the OJ tool, the MCP tool and the CLI print the same fields.

-Claude
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

# The page's silence watchdog floor (silence-watchdog.ts SILENCE_RMS_FLOOR).
AUDIBLE_RMS_FLOOR: float = 0.001
# How far back the master level is read: about two mirror publishes.
LEVEL_WINDOW_S: float = 2.0
# A stopped deck this close to its duration has finished, not paused.
ENDED_SLACK_MS: int = 500
# Toast ids the page raises when its output is not reaching the room.
_SILENT_TOASTS = frozenset({"silent-while-playing", "output-stalled-while-rendering", "output-device-unreachable"})


@dataclass
class MasterLevelWindow:
    """The page's master RMS readings from the last ``LEVEL_WINDOW_S`` seconds of mirror publishes."""

    readings: deque[tuple[float, float]] = field(default_factory=lambda: deque(maxlen=64))

    def observe(self, mirror: Mapping[str, Any], now_s: float | None = None) -> None:
        master = mirror.get("master")
        rms = master.get("rms") if isinstance(master, Mapping) else None
        if isinstance(rms, (int, float)) and not isinstance(rms, bool) and rms >= 0:
            self.readings.append((monotonic() if now_s is None else now_s, float(rms)))

    def peak(self, now_s: float | None = None) -> float | None:
        """Loudest reading inside the window; None when the page sent none."""
        now = monotonic() if now_s is None else now_s
        recent = [rms for at, rms in self.readings if now - at <= LEVEL_WINDOW_S]
        return max(recent) if recent else None


def master_level_window(app: Any) -> MasterLevelWindow:
    """The app's one window, made on first use."""
    window = getattr(app.state, "room_master_levels", None)
    if not isinstance(window, MasterLevelWindow):
        window = MasterLevelWindow()
        app.state.room_master_levels = window
    return window


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def deck_stems(stems: Any) -> dict[str, Any]:
    """``loaded``, ``loading``, ``none`` (no stem bundle), ``not_loaded`` with what to do, or ``unknown`` (not reported)."""
    if not isinstance(stems, Mapping):
        return {"state": "unknown", "hint": None}
    status = stems.get("status") if isinstance(stems, Mapping) else None
    error = stems.get("error") if isinstance(stems, Mapping) else None
    if status == "ready":
        return {"state": "loaded", "hint": None}
    if status == "loading":
        return {"state": "loading", "hint": "stems are loading; wait a few seconds and read again"}
    if isinstance(error, str) and "no stem bundle" in error:
        return {"state": "none", "hint": "this track has no stems; stem actions cannot work on it"}
    return {"state": "not_loaded", "hint": "load stems first: opendj stem_load <deck>", "error": error}


def deck_summary(deck: Mapping[str, Any]) -> dict[str, Any]:
    """One deck: what is on it, where it is, how long is left, and whether it has ended."""
    position = deck.get("position")
    position_ms = _int(position.get("ms")) if isinstance(position, Mapping) else None
    duration_ms = _int(deck.get("duration_ms"))
    loaded = isinstance(deck.get("stable_id"), str) and bool(deck.get("stable_id"))
    remaining_ms = max(0, duration_ms - position_ms) if duration_ms is not None and position_ms is not None else None
    playing = deck.get("playing") is True
    ended = loaded and not playing and remaining_ms is not None and remaining_ms <= ENDED_SLACK_MS
    return {
        "stable_id": deck.get("stable_id") if loaded else None,
        "title": deck.get("title"),
        "playing": playing,
        "audible": deck.get("audible") is True,
        "position_ms": position_ms,
        "duration_ms": duration_ms,
        "remaining_ms": remaining_ms,
        "ended": ended,
        "stems": deck_stems(deck.get("stems")),
    }


def _audible(mirror: Mapping[str, Any], peak: float | None, live: list[int]) -> tuple[bool, str]:
    """Whether the room hears music, with the plain reason."""
    if mirror.get("mirror_stale") is True:
        return False, "the performance page stopped reporting"
    toasts = mirror.get("toasts")
    faults = [t.get("id") for t in toasts if isinstance(t, Mapping)] if isinstance(toasts, list) else []
    fault = next((f for f in faults if f in _SILENT_TOASTS), None)
    if peak is None:
        return False, "the page reports no master output level"
    if peak < AUDIBLE_RMS_FLOOR:
        if live:
            return False, f"master output is silent although deck {live[0]} says it is playing"
        return False, "nothing is playing"
    if fault is not None:
        return False, f"the page reports {fault}"
    return True, f"master output level {peak:.3f} over the last {LEVEL_WINDOW_S:.0f} s"


def summarize_room(mirror: Mapping[str, Any], peak_rms: float | None) -> dict[str, Any]:
    """The room in one document: audible or not and why, live decks, Auto DJ arming, per-deck time left."""
    raw_decks = mirror.get("decks")
    decks = {
        str(number): deck_summary(deck)
        for number, deck in (raw_decks.items() if isinstance(raw_decks, Mapping) else ())
        if str(number).isdigit() and isinstance(deck, Mapping)
    }
    live = sorted(int(n) for n, d in decks.items() if d["playing"] or d["audible"])
    audible, reason = _audible(mirror, peak_rms, live)
    next_mix = mirror.get("auto_play_next")
    autoplay_on = mirror.get("autoplay_enabled")
    return {
        "audible": audible,
        "audible_reason": reason,
        "master_rms_peak": peak_rms,
        "live_decks": live,
        "autoplay_on": autoplay_on if isinstance(autoplay_on, bool) else None,
        "autoplay_disarm_reason": mirror.get("autoplay_disarm_reason"),
        "next_transition_armed": next_mix.get("armed") if isinstance(next_mix, Mapping) else None,
        "next_transition_phase": next_mix.get("phase") if isinstance(next_mix, Mapping) else None,
        "decks": decks,
    }


__all__ = [
    "AUDIBLE_RMS_FLOOR",
    "LEVEL_WINDOW_S",
    "MasterLevelWindow",
    "deck_stems",
    "deck_summary",
    "master_level_window",
    "summarize_room",
]
