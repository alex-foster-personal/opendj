"""OJ builds a Set of the length asked for, in a mixable order, and checks it (B15).

[if] OJ saves the whole playlist as a 60 minute set [then] it tells him a set exists that does not, [else stop].
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest

from apps.engine_core.assistant import approval_modes as am
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.sets import TOOLS
from tests.engine_core.oj_tool_rig import OjRig, SeedTrack, oj_rig

pytestmark = pytest.mark.requirement("OJ-16248")

KEYS = ("8A", "9A", "10A", "11A", "8B", "9B", "10B", "11B")
#: Twenty five-minute tracks: 100 minutes, keyed and tempo'd so the app's solver can order them.
LIBRARY: tuple[SeedTrack, ...] = tuple(
    SeedTrack(f"sb-{n:03d}", f"Track {n}", f"Artist {n % 4}", bpm=120.0 + n % 8, key=KEYS[n % 8], duration_ms=300_000)
    for n in range(20)
)


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-set-build"), LIBRARY) as running:
        yield running


def _playlist(rig: OjRig) -> str:
    created = httpx.post(f"{rig.base_url}/api/v1/playlists", json={"name": f"Pool {uuid.uuid4().hex[:6]}"}, timeout=15)
    created.raise_for_status()
    playlist_id = created.json()["playlist_id"]
    added = httpx.post(
        f"{rig.base_url}/api/v1/playlists/{playlist_id}/items:add",
        json={"stable_ids": [t.stable_id for t in LIBRARY]},
        timeout=15,
    )
    added.raise_for_status()
    return playlist_id


def test_a_sixty_minute_set_is_about_sixty_minutes_in_the_solved_order(rig: OjRig) -> None:
    """[if] a 60 minute set holds the whole 100 minute pool [then] OJ ignored the length, [else stop]."""
    playlist_id = _playlist(rig)
    built = rig.run_tool("set_build", {"playlist_id": playlist_id, "name": "Sixty", "minutes": 60})
    assert built["count"] == 12 and built["minutes"] == 60.0
    solved = httpx.post(
        f"{rig.base_url}/api/v1/play-it/{playlist_id}/solve", json={"duration_min": 60}, timeout=30
    ).json()["proposed_order"]
    assert built["order"] == solved[:12], "the set follows the app's own solved order"
    shown = rig.run_tool("set_show", {"playlist_id": playlist_id, "set_id": built["set_id"]})["set"]
    assert shown["entries"] == built["order"], "what OJ reports is what was saved"
    assert built["checked"] is True


def test_a_pool_shorter_than_asked_says_so(rig: OjRig) -> None:
    """[if] OJ asked for 3 hours from a 100 minute pool says it built 3 hours [then] it misleads him, [else stop]."""
    playlist_id = _playlist(rig)
    built = rig.run_tool("set_build", {"playlist_id": playlist_id, "name": "Long", "minutes": 180})
    assert built["count"] == 20 and built["minutes"] == 100.0
    assert "short" in built["note"]


def test_saving_the_whole_playlist_for_a_shorter_set_fails_plainly(rig: OjRig) -> None:
    """[if] set_create saves a 100 minute playlist as a 60 minute set [then] the 60 Min set bug is back, [else stop]."""
    playlist_id = _playlist(rig)
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_create", {"playlist_id": playlist_id, "name": "60 Min", "minutes": 60})
    assert caught.value.code == "invalid_arguments"
    assert "100 minutes" in caught.value.message and "set_build" in caught.value.message
    listed = rig.run_tool("set_list", {"playlist_id": playlist_id})["sets"]
    assert listed == [], "nothing was saved"


def test_set_build_asks_like_any_library_edit() -> None:
    """[if] set_build reads as a read or sits in no group [then] it runs unasked or always asks, [else stop]."""
    spec = next(s for s in TOOLS if s.name == "set_build")
    assert spec.gate == "confirm" and am.group_of_tool("set_build") == "library"
