"""Cards name tracks and playlists, never raw ids; a refused model address has its own code (OJ-15435)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant.agent import REFUSED_CODE, UNREACHABLE_CODE, UpstreamUnreachable, _refused, error_code
from apps.engine_core.assistant.display_names import track_display
from tests.engine_core.test_assistant_agent import (
    SEEDED_TITLE,
    USER,
    Upstream,
    call_frames,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
)


@pytest.mark.requirement("OJ-15435")
def test_a_held_deck_load_carries_the_tracks_name(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a held deck_load carries only its id [then] the card cannot say which track will load, [else stop]."""
    upstream = Upstream(script=[call_frames(("l1", "deck_load", json.dumps({"deck": 2, "stable_id": "agent-001"})))])
    with rig(tmp_path, clean_env, upstream) as r:
        events = r.run([USER])
    call = next(e for e in events if e.type == "tool_call")
    assert call.names == {"agent-001": f"{SEEDED_TITLE} by Artist"}


@pytest.mark.requirement("OJ-15435")
def test_an_unknown_id_gets_no_name_rather_than_failing_the_turn(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] an id the library lacks breaks the turn or invents a name [then] the card misleads or OJ stops, [else stop]."""
    upstream = Upstream(script=[call_frames(("l1", "deck_load", json.dumps({"deck": 2, "stable_id": "no-such"})))])
    with rig(tmp_path, clean_env, upstream) as r:
        events = r.run([USER])
    call = next(e for e in events if e.type == "tool_call")
    assert call.names == {}
    assert events[-1].type == "done" and events[-1].reason == "needs_confirmation"


@pytest.mark.requirement("OJ-15435")
def test_track_display_joins_title_and_artists() -> None:
    """[if] the artist list prints as one comma-jammed string [then] the card reads badly, [else stop]."""
    assert track_display({"title": "Outomorrow", "artist": "KAS-ST,Anyma"}) == "Outomorrow by KAS-ST, Anyma"
    assert track_display({"title": "Solo", "artist": ""}) == "Solo"
    assert track_display({"title": ""}) is None


@pytest.mark.requirement("OJ-15435")
def test_a_refused_connection_is_not_reported_as_no_internet() -> None:
    """[if] a closed port reads as 'check the internet' [then] the owner looks in the wrong place, [else stop]."""
    request = httpx.Request("POST", "http://127.0.0.1:1/chat/completions")
    refused = httpx.ConnectError("[Errno 61] Connection refused", request=request)
    assert _refused(refused) is True
    assert _refused(httpx.ConnectTimeout("", request=request)) is False
    assert error_code(UpstreamUnreachable("x", refused=True)) == REFUSED_CODE
    assert error_code(UpstreamUnreachable("x")) == UNREACHABLE_CODE
