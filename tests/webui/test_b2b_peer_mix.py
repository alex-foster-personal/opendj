"""LINK-27: the peer's mix view in ``GET /api/v1/b2b/now-playing`` (EQ, filter, faders, FX, level).

The mirror documents are the shape ``buildUiMirror`` publishes (ui-mirror.ts): the mixer
strips under ``mixer.channels`` keyed by deck id, the master-bus ``beat_fx`` view, and
``level_peak`` per deck.

[if] the page publishes a strip, beat FX and a level [then] each deck carries eq/filter/fader/assign/level
     and the answer carries crossfader and master_fx, [else stop].
[if] an older page omits mixer, beat_fx and level_peak [then] every new field is null, never a default, [else stop].
[if] a value is out of 0..1 or not a number [then] it is null, never clamped into range, [else stop].
[if] the peer's beat FX rack is off in its build [then] master_fx is [] (not null), [else stop].
"""

from __future__ import annotations

from time import monotonic
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.b2b_session.peer_now_playing import shape_channel, shape_master_fx
from apps.webui.server.routes import b2b_peer

pytestmark = [pytest.mark.requirement("LINK-27")]

NEW_DECK_FIELDS = ("eq", "filter", "fader", "crossfader_assign", "stem_eq_mode", "level")


class _FlagsOn:
    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return True


def _deck(**extra: Any) -> dict[str, Any]:
    return {
        "stable_id": "sid-mix-1",
        "title": "Fixture Song",
        "artist": "Fixture Artist",
        "key": "Am",
        "bpm": 120.0,
        "effective_bpm": 120.0,
        "position": {"ms": 30_000},
        "playing": True,
        "duration_ms": 240_000,
        "beat_at_position": 60.0,
        **extra,
    }


def _strip(**over: Any) -> dict[str, Any]:
    return {
        "deck_id": 1,
        "trim": 0.5,
        "eq_high": 0.75,
        "eq_mid": 0.5,
        "eq_low": 0.0,
        "filter": 0.3,
        "fader": 0.8,
        "assign": "A",
        "cue_enabled": False,
        "stem_eq_mode": False,
        **over,
    }


def _now_playing(mirror: dict[str, Any]) -> dict[str, Any]:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.state.feature_flags = _FlagsOn()
    app.state.ui_mirror = mirror
    app.state.ui_mirror_received_monotonic = monotonic()
    response = TestClient(app).get("/api/v1/b2b/now-playing")
    assert response.status_code == 200, response.text
    return response.json()


def test_mix_fields_present_from_a_current_page() -> None:
    mirror = {
        "master_deck": 1,
        "decks": {"1": _deck(level_peak=0.42)},
        "mixer": {"crossfader": 0.25, "master": 0.9, "channels": {"1": _strip()}},
        "beat_fx": {
            "enabled": True,
            "effect": "echo",
            "beats": 0.5,
            "level": 0.6,
            "available": True,
            "spliced": True,
            "tempo_bpm": 120.0,
        },
    }
    body = _now_playing(mirror)
    deck = body["decks"][0]
    assert deck["eq"] == {"low": 0.0, "mid": 0.5, "high": 0.75}
    assert deck["filter"] == 0.3 and deck["fader"] == 0.8
    assert deck["crossfader_assign"] == "A" and deck["stem_eq_mode"] is False
    assert deck["level"] == 0.42
    assert body["crossfader"] == 0.25
    assert body["master_fx"] == [{"name": "echo", "on": True, "beats": 0.5, "level": 0.6}]


def test_older_page_without_mix_answers_null_for_every_new_field() -> None:
    body = _now_playing({"master_deck": 1, "decks": {"1": _deck()}})
    deck = body["decks"][0]
    missing = [f for f in NEW_DECK_FIELDS if f not in deck]
    assert missing == [], f"new fields must be present (as null) for an older page, missing {missing}"
    assert {f: deck[f] for f in NEW_DECK_FIELDS} == dict.fromkeys(NEW_DECK_FIELDS)
    assert body["crossfader"] is None and body["master_fx"] is None
    # Control: the pre-existing fields still answer, so the null is about the mix only.
    assert deck["title"] == "Fixture Song" and deck["bpm"] == 120.0


def test_null_level_from_a_page_without_an_audio_graph_stays_null() -> None:
    mirror = {"master_deck": 1, "decks": {"1": _deck(level_peak=None)}, "mixer": {"channels": {"1": _strip()}}}
    deck = _now_playing(mirror)["decks"][0]
    assert deck["level"] is None
    assert deck["fader"] == 0.8, "control: the strip still answers beside the null level"


def test_out_of_range_or_wrong_type_is_null_not_clamped() -> None:
    shaped = shape_channel(_strip(eq_high=1.4, eq_mid="0.5", filter=True, fader=-0.1, assign="C", stem_eq_mode=1))
    assert shaped["eq"] == {"low": 0.0, "mid": None, "high": None}
    assert shaped["filter"] is None and shaped["fader"] is None
    assert shaped["crossfader_assign"] is None and shaped["stem_eq_mode"] is None
    assert shape_channel(None) == {
        "eq": None,
        "filter": None,
        "fader": None,
        "crossfader_assign": None,
        "stem_eq_mode": None,
    }


def test_master_fx_rack_off_is_empty_not_null() -> None:
    assert shape_master_fx({"enabled": False, "effect": "delay", "available": False}) == []
    assert shape_master_fx(None) is None
    assert shape_master_fx({"enabled": False, "effect": "delay", "beats": 1, "level": 0.5, "available": True}) == [
        {"name": "delay", "on": False, "beats": 1.0, "level": 0.5}
    ]
