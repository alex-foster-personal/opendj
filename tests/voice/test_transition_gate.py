"""R-VOICE-1: a voice search or "next track" is deferred while a blend is near or running.

The handlers run for real against the in-memory event bus; only the mirror
reader, the gate's input, is a stand-in.
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.voice import actions, grammar, transition_gate
from tests.voice.helpers import events_of_kind, make_intent


def _dispatch(ctx: Any, transcript: str) -> actions.Response:
    intent = grammar.parse(transcript)
    assert intent is not None
    return actions.default_registry().dispatch(intent, ctx)


@pytest.mark.requirement("VOICE-15560")
def test_next_track_during_a_blend_is_deferred_and_publishes_nothing(voice_context: Any) -> None:
    """[if] the mirror says transitioning and the transcript is "next track" [then] nothing is published, no dispatch is marked and the reply is transition_defer:transitioning with meta.blocked, [else stop]."""
    voice_context.mirror_reader = lambda: {"transition": {"state": "transitioning"}}

    resp = _dispatch(voice_context, "next track")

    assert resp.reply == "transition_defer:transitioning"
    assert resp.published is False
    assert resp.meta == {"blocked": True}
    assert events_of_kind(voice_context.event_bus, "ADVANCE_QUEUE") == []
    assert voice_context.last_dispatch_at is None


def _raise() -> dict[str, Any]:
    raise OSError("engine not reachable")


@pytest.mark.requirement("VOICE-15560")
@pytest.mark.parametrize("reader", [_raise, lambda: {}, lambda: None, lambda: {"transition": {}}])
def test_an_unreadable_mirror_defers_advance_queue_as_unknown(voice_context: Any, reader: Any) -> None:
    """[if] the mirror reader raises or returns no transition [then] ADVANCE_QUEUE is deferred with transition_defer:unknown, [else stop]."""
    voice_context.mirror_reader = reader

    resp = actions.handle_advance_queue(make_intent("ADVANCE_QUEUE", raw="next track"), voice_context)

    assert resp.reply == "transition_defer:unknown"
    assert resp.published is False
    assert events_of_kind(voice_context.event_bus, "ADVANCE_QUEUE") == []


@pytest.mark.requirement("VOICE-15560")
@pytest.mark.parametrize("reader", [None, lambda: {"transition": {"state": "idle"}}])
def test_idle_or_no_reader_publishes_search_and_advance_as_before(voice_context: Any, reader: Any) -> None:
    """[if] the state is idle or no mirror reader is configured [then] SEARCH and ADVANCE_QUEUE publish as before, [else stop]."""
    voice_context.mirror_reader = reader

    advanced = actions.handle_advance_queue(make_intent("ADVANCE_QUEUE", raw="next track"), voice_context)
    searched = actions.handle_search(make_intent("SEARCH", {"query": "daft punk"}), voice_context)

    assert (advanced.reply, advanced.published) == ("advance_queue", True)
    assert (searched.reply, searched.published) == ("search:daft punk", True)
    assert len(events_of_kind(voice_context.event_bus, "ADVANCE_QUEUE")) == 1
    assert len(events_of_kind(voice_context.event_bus, "SEARCH")) == 1


@pytest.mark.requirement("VOICE-15560")
def test_the_gate_maps_each_state_to_its_reason() -> None:
    """[if] the mirror names approaching, transitioning, idle or nothing [then] defer_reason names that state, passes idle, and calls the rest unknown, [else stop]."""
    assert transition_gate.defer_reason({"transition": {"state": "approaching"}}) == "transition_defer:approaching"
    assert transition_gate.defer_reason({"transition": {"state": "idle"}}) is None
    assert transition_gate.defer_reason("not a mirror") == "transition_defer:unknown"
    assert transition_gate.gate(None) is None
