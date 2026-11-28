"""AUTOPLAY-16250: Auto DJ's health in one read, built from what the performance page published on its mirror.

Pure functions over the mirror document; the route lives in ``routes/dj_transition.py``
(``GET /api/v1/dj/transition/autoplay-health``), the CLI twin is ``opendj dj autoplay-health`` and the MCP twin is
``dj_autoplay_health``. A new fallback (the page's ``autoplay_fallback.seq`` moving) is announced once on the event
bus as ``health.changed`` with ``source: "autoplay"``, so an agent listening on ``/api/v1/events`` refetches this read.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from apps.shared import events

DECK_IDS: tuple[str, ...] = ("1", "2", "3", "4")
#: The bus topic agents already refetch health on; the same string as apps.engine_core.ws (webui may not import it).
TOPIC_HEALTH_CHANGED: str = "health.changed"


# ----- helpers ------------------------------------------------------------
def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _deck(deck_id: str, state: Mapping[str, Any]) -> dict[str, Any]:
    """One deck: its track, length, position, what is left, and whether it stopped at the end of its track."""
    duration = _number(state.get("duration_ms"))
    position = _number(_mapping(state.get("position")).get("ms"))
    remaining = max(0.0, duration - position) if duration is not None and position is not None else None
    stop = _mapping(state.get("last_stop"))
    stable_id = state.get("stable_id")
    ended = (
        state.get("playing") is not True
        and stable_id is not None
        and stop.get("cause") == "end-of-track"
        and stop.get("stable_id") == stable_id
    )
    return {
        "deck": int(deck_id),
        "stable_id": stable_id,
        "playing": state.get("playing") is True,
        "duration_ms": duration if duration is None else int(duration),
        "position_ms": position,
        "remaining_ms": remaining,
        "ended": ended,
    }


def _last_error(mirror: Mapping[str, Any]) -> str | None:
    """The stall banner's headline when AutoPlay stopped, else why the last planned transition did not run."""
    stall = _mapping(mirror.get("autoplay_stall"))
    if stall.get("headline"):
        return str(stall["headline"])
    run = _mapping(_mapping(mirror.get("auto_play_next")).get("run"))
    if run.get("path") == "none" and run.get("reason"):
        return str(run["reason"])
    return None


# ----- public -------------------------------------------------------------
def build(mirror: Mapping[str, Any]) -> dict[str, Any]:
    """The health document: on or off, armed and why not, next track, the next transition, last error and fallback."""
    decks_doc = _mapping(mirror.get("decks"))
    decks = [_deck(deck_id, _mapping(decks_doc.get(deck_id))) for deck_id in DECK_IDS if deck_id in decks_doc]
    master_id = mirror.get("master_deck")
    master = next((row for row in decks if row["deck"] == master_id), None)
    decision = _mapping(mirror.get("autoplay_decision"))
    next_plan = _mapping(mirror.get("auto_play_next"))
    return {
        "enabled": mirror.get("autoplay_enabled") is True,
        "armed": mirror.get("autoplay_armed") is True,
        "disarm_reason": mirror.get("autoplay_disarm_reason"),
        "next_track": decision.get("track") or next_plan.get("incoming"),
        "next_transition_armed": next_plan.get("armed") is True,
        "decision": {key: decision.get(key) for key in ("phase", "track", "in_deck", "due_ms", "reason")},
        "last_error": _last_error(mirror),
        "last_fallback": mirror.get("autoplay_fallback"),
        "master": master,
        "decks": decks,
    }


def announce_new_fallback(previous: Mapping[str, Any] | None, current: Mapping[str, Any]) -> None:
    """One ``health.changed`` event per new fallback the page reports; a republish of the same one is silent."""
    fallback = current.get("autoplay_fallback")
    if not isinstance(fallback, Mapping):
        return
    prior = _mapping((previous or {}).get("autoplay_fallback"))
    if prior.get("seq") == fallback.get("seq") and prior.get("at") == fallback.get("at"):
        return
    events.publish(TOPIC_HEALTH_CHANGED, {"source": "autoplay", "autoplay_fallback": dict(fallback)})
