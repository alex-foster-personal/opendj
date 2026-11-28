"""OJ's set_create with its own running order (stable_ids), against a real engine (SET-16245).

[if] OJ saves a set from an ordered id list [then] the set plays that order, not the playlist's, [else stop].
[if] OJ names a track that is not in the playlist [then] the tool fails instead of dropping it, [else stop].
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, oj_rig

pytestmark = pytest.mark.requirement("SET-16245")

SEED_IDS: list[str] = [track.stable_id for track in SEED_TRACKS]


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-set-ids")) as running:
        yield running


def _playlist(rig: OjRig) -> str:
    created = httpx.post(
        f"{rig.base_url}/api/v1/playlists", json={"name": f"OJ ids {uuid.uuid4().hex[:6]}"}, timeout=15.0
    )
    created.raise_for_status()
    playlist_id = created.json()["playlist_id"]
    added = httpx.post(
        f"{rig.base_url}/api/v1/playlists/{playlist_id}/items:add", json={"stable_ids": SEED_IDS}, timeout=15.0
    )
    added.raise_for_status()
    return playlist_id


def test_oj_saves_its_own_running_order(rig: OjRig) -> None:
    """[if] set_create gets the seed ids reversed [then] the saved set lists them reversed, [else stop]."""
    playlist_id = _playlist(rig)
    order = list(reversed(SEED_IDS))
    created = rig.run_tool("set_create", {"playlist_id": playlist_id, "name": "OJ order", "stable_ids": order})["set"]
    assert created["entries"] == order


def test_oj_unknown_id_is_a_tool_failure(rig: OjRig) -> None:
    """[if] set_create names an id outside the playlist [then] the tool raises, [else stop]."""
    playlist_id = _playlist(rig)
    with pytest.raises(ToolFailure):
        rig.run_tool(
            "set_create", {"playlist_id": playlist_id, "name": "Bad", "stable_ids": [SEED_IDS[0], "not-a-track"]}
        )
