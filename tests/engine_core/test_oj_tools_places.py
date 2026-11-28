"""OJ's view_open (take me there) against a real engine on loopback (oj_tool_rig).

[if] view_open names a place that is not there, moves the screen while a deck plays, or drifts from opendj view_open
[then] OJ takes the DJ somewhere wrong or moves the room's screen, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.approval_modes import group_of_tool
from apps.engine_core.assistant.oj_tools.places import AUDIBLE_REASON, VIEW_OPEN_KEYS
from apps.opendj_cli.catalog import VERBS, VIEW_OPEN_MODES
from tests.engine_core.oj_tool_rig import OjRig, oj_rig


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with oj_rig(tmp_path) as running:
        yield running


def _playlist(rig: OjRig, name: str) -> str:
    answer = httpx.post(f"{rig.base_url}/api/v1/playlists", json={"name": name})
    assert answer.status_code in (200, 201), answer.text
    playlist_id: str = answer.json()["playlist_id"]
    return playlist_id


def _set(rig: OjRig, playlist_id: str, name: str) -> int:
    answer = httpx.post(f"{rig.base_url}/api/v1/playlists/{playlist_id}/sets", json={"name": name})
    assert answer.status_code in (200, 201), answer.text
    set_id: int = answer.json()["id"]
    return set_id


def test_view_open_is_a_view_tool_with_the_verbs_arguments(rig: OjRig) -> None:
    """[if] view_open runs unasked with View unticked, or its keys differ from opendj view_open [then] OJ and the CLI disagree, [else stop]."""
    tool = rig.tool("view_open")
    assert tool.gate == "confirm"
    assert group_of_tool("view_open") == "view"
    assert "CLI: opendj view_open" in tool.description
    assert list(tool.parameters["properties"]) == list(VIEW_OPEN_KEYS)
    assert [argument.key for argument in VERBS["view_open"].args] == list(VIEW_OPEN_KEYS)
    assert tool.parameters["properties"]["mode"]["enum"] == list(VIEW_OPEN_MODES)


def test_a_playlist_that_exists_is_opened_with_its_name(rig: OjRig) -> None:
    """[if] OJ opens a playlist he just made [then] the answer names it and says the panel moves, [else stop]."""
    playlist_id = _playlist(rig, "Warm Up")
    result = rig.run_tool("view_open", {"place": "playlist", "playlist_id": playlist_id})
    assert result == {"place": {"place": "playlist", "playlist_id": playlist_id, "name": "Warm Up"}, "jumped": True}


def test_a_set_opens_its_own_tab_not_only_its_playlist(rig: OjRig) -> None:
    """[if] OJ opens a named set [then] the place carries the playlist and the set id, [else stop]."""
    playlist_id = _playlist(rig, "Friday")
    set_id = _set(rig, playlist_id, "Peak hour")
    result = rig.run_tool("view_open", {"place": "set", "playlist_id": playlist_id, "set_id": set_id})
    assert result["place"] == {"place": "set", "playlist_id": playlist_id, "set_id": set_id, "name": "Peak hour"}
    assert result["jumped"] is True


@pytest.mark.parametrize(
    ("args", "place"),
    [
        ({"place": "track", "stable_id": "oj-001"}, {"place": "track", "stable_id": "oj-001", "name": "Night Drive"}),
        ({"place": "deck", "deck": 2}, {"place": "deck", "deck": 2}),
        ({"place": "mode", "mode": "library"}, {"place": "mode", "mode": "library"}),
    ],
)
def test_track_deck_and_mode_places(rig: OjRig, args: dict[str, Any], place: dict[str, Any]) -> None:
    """[if] OJ opens a track, a deck or a mode [then] the place comes back checked and the panel moves, [else stop]."""
    assert rig.run_tool("view_open", args) == {"place": place, "jumped": True}


@pytest.mark.parametrize(
    "args",
    [
        {"place": "playlist", "playlist_id": "no-such-playlist"},
        {"place": "track", "stable_id": "no-such-track"},
    ],
)
def test_a_place_that_is_gone_fails_naming_404(rig: OjRig, args: dict[str, Any]) -> None:
    """[if] the playlist or track is gone [then] view_open fails engine_error naming 404 and nothing moves, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("view_open", args)
    assert caught.value.code == "engine_error"
    assert "404" in caught.value.message


def test_a_deleted_set_fails_naming_404(rig: OjRig) -> None:
    """[if] the set was deleted [then] view_open fails engine_error naming 404, [else stop]."""
    playlist_id = _playlist(rig, "Sunday")
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("view_open", {"place": "set", "playlist_id": playlist_id, "set_id": 999})
    assert (caught.value.code, "404" in caught.value.message) == ("engine_error", True)


def test_while_a_deck_is_audible_oj_never_moves_the_screen(rig: OjRig) -> None:
    """[if] a deck is audible [then] view_open answers jumped false with the reason, whatever was asked, [else stop]."""
    loud = replace(rig, audible=True)
    result = loud.run_tool("view_open", {"place": "mode", "mode": "library"})
    assert result == {"place": {"place": "mode", "mode": "library"}, "jumped": False, "reason": AUDIBLE_REASON}


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"place": "screen"},
        {"place": "playlist"},
        {"place": "set", "playlist_id": "p"},
        {"place": "deck", "deck": 9},
        {"place": "mode", "mode": "gig"},
        {"place": "mode", "mode": "library", "deck": 1},
        {"place": "track", "stable_id": ""},
    ],
)
def test_bad_arguments_fail_invalid_arguments(rig: OjRig, args: dict[str, Any]) -> None:
    """[if] view_open gets an unknown place, a missing or extra key, or an out-of-range value [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("view_open", args)
    assert caught.value.code == "invalid_arguments"
