"""OJ finds a Set by name in one call (the wargame turn that burned eight steps).

[if] the user names a Set saved on one of several playlists [then] set_find returns it with its ids in one call, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.set_find import name_matches
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, oj_rig

pytestmark = pytest.mark.requirement("OJ-16271")


def _engine(rig: OjRig, method: str, path: str, body: object) -> dict:
    response = httpx.request(method, f"{rig.base_url}{path}", json=body, timeout=15.0)
    response.raise_for_status()
    return response.json()


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-set-find")) as running:
        for index, playlist_name in enumerate(["Warm up", "Vocal house", "Peak time"]):
            playlist_id = _engine(running, "POST", "/api/v1/playlists", {"name": playlist_name})["playlist_id"]
            ids = [track.stable_id for track in SEED_TRACKS]
            _engine(running, "POST", f"/api/v1/playlists/{playlist_id}/items:add", {"stable_ids": ids})
            set_name = ["Friday opener", "60 Min Vocal Set", "Closing hour"][index]
            _engine(running, "POST", f"/api/v1/playlists/{playlist_id}/sets", {"name": set_name})
        yield running


def test_a_set_on_one_of_several_playlists_is_found_in_one_call(rig: OjRig) -> None:
    """[if] OJ looks for "vocal set" [then] one call returns the Set with its playlist and set ids, [else stop]."""
    found = rig.run_tool("set_find", {"name": "vocal set"})
    assert [(row["playlist_name"], row["name"], row["entry_count"]) for row in found["sets"]] == [
        ("Vocal house", "60 Min Vocal Set", len(SEED_TRACKS))
    ]
    assert isinstance(found["sets"][0]["set_id"], int)
    assert found["total_sets_searched"] == 3


def test_a_playlist_name_match_is_returned_too(rig: OjRig) -> None:
    """[if] the words name a playlist rather than a Set [then] it comes back under playlists, [else stop]."""
    found = rig.run_tool("set_find", {"name": "peak"})
    assert [row["name"] for row in found["playlists"]] == ["Peak time"]


def test_no_match_lists_the_saved_set_names(rig: OjRig) -> None:
    """[if] nothing matches [then] the answer says so and lists the saved Set names, [else stop]."""
    found = rig.run_tool("set_find", {"name": "techno marathon"})
    assert found["sets"] == [] and found["playlists"] == []
    assert "60 Min Vocal Set" in found["hint"]


def test_blank_name_is_refused(rig: OjRig) -> None:
    """[if] the name is blank [then] invalid_arguments before any read, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_find", {"name": "  "})
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize(("query", "name", "hit"), [("vocal set", "60 Min Vocal Set", True), ("vocal", "Peak", False)])
def test_every_word_must_match(query: str, name: str, hit: bool) -> None:
    """[if] a query word is missing from the name [then] it is no match, [else stop]."""
    assert name_matches(query, name) is hit
