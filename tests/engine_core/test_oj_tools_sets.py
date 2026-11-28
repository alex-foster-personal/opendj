"""OJ's set tools against a real engine on loopback (oj_tool_rig).

[if] a set tool drops a write or hides a 404 [then] OJ tells the user a set or target exists that does not, [else stop].
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.sets import TOOLS
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, oj_rig

SEED_IDS: list[str] = [track.stable_id for track in SEED_TRACKS]


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-sets")) as running:
        yield running


def _engine(rig: OjRig, method: str, path: str, body: object) -> dict:
    """Seed through the engine's own routes (the rig seeds tracks only), failing on any non-2xx."""
    response = httpx.request(method, f"{rig.base_url}{path}", json=body, timeout=15.0)
    response.raise_for_status()
    return response.json()


def _playlist(rig: OjRig) -> str:
    """A fresh playlist holding every seed track, in seed order."""
    created = _engine(rig, "POST", "/api/v1/playlists", {"name": f"OJ set {uuid.uuid4().hex[:6]}"})
    playlist_id = created["playlist_id"]
    _engine(rig, "POST", f"/api/v1/playlists/{playlist_id}/items:add", {"stable_ids": SEED_IDS})
    return playlist_id


def _component(rig: OjRig, playlist_id: str, slot: str, stable_ids: list[str]) -> int:
    body = {"name": slot.title(), "slot": slot, "stable_ids": stable_ids}
    return _engine(rig, "POST", f"/api/v1/playlists/{playlist_id}/components", body)["id"]


def test_a_created_set_is_listed(rig: OjRig) -> None:
    """[if] OJ creates a set on a playlist [then] set_list returns it with the playlist's tracks, [else stop]."""
    playlist_id = _playlist(rig)
    created = rig.run_tool("set_create", {"playlist_id": playlist_id, "name": "Friday warm-up"})["set"]
    assert created["entries"] == SEED_IDS
    listed = rig.run_tool("set_list", {"playlist_id": playlist_id})["sets"]
    assert [(row["set_id"], row["name"], row["entry_count"]) for row in listed] == [
        (created["set_id"], "Friday warm-up", 3)
    ]
    shown = rig.run_tool("set_show", {"playlist_id": playlist_id, "set_id": created["set_id"]})["set"]
    assert shown["entries"] == SEED_IDS and shown["runs"] == []


def test_a_sixty_minute_target_is_reported_by_set_show(rig: OjRig) -> None:
    """[if] OJ sets a 60 minute target [then] set_show reports a 3600 s target, and null clears it, [else stop]."""
    playlist_id = _playlist(rig)
    assert rig.run_tool("set_target", {"playlist_id": playlist_id, "target_s": 3600})["target_s"] == 3600.0
    shown = rig.run_tool("set_show", {"playlist_id": playlist_id})
    assert shown["set"] is None
    assert shown["summary"]["target_s"] == 3600.0
    assert shown["summary"]["over_s"] < 0
    rig.run_tool("set_target", {"playlist_id": playlist_id, "target_s": None})
    assert rig.run_tool("set_show", {"playlist_id": playlist_id})["summary"]["target_s"] is None


def test_a_skipped_track_leaves_the_summary(rig: OjRig) -> None:
    """[if] OJ skips a track in a set [then] the summary's played length drops and counts it skipped, [else stop]."""
    playlist_id = _playlist(rig)
    before = rig.run_tool("set_show", {"playlist_id": playlist_id})["summary"]
    after = rig.run_tool("set_skip", {"playlist_id": playlist_id, "stable_id": "oj-002", "skipped": True})
    assert after["played_s"] < before["played_s"]
    assert (after["skipped"], after["skipped_ids"]) == (1, ["oj-002"])
    back = rig.run_tool("set_skip", {"playlist_id": playlist_id, "stable_id": "oj-002", "skipped": False})
    assert (back["skipped"], back["played_s"]) == (0, before["played_s"])


def test_set_update_parts_replaces_the_route(rig: OjRig) -> None:
    """[if] OJ replaces a set's parts [then] the set answers the new component ids, [else stop]."""
    playlist_id = _playlist(rig)
    opener = _component(rig, playlist_id, "opener", ["oj-003"])
    peak = _component(rig, playlist_id, "peak", ["oj-002"])
    created = rig.run_tool("set_create", {"playlist_id": playlist_id, "name": "Route", "parts": [opener]})["set"]
    assert created["parts"] == [opener]
    args = {"playlist_id": playlist_id, "set_id": created["set_id"], "parts": [opener, peak]}
    assert rig.run_tool("set_update_parts", args)["set"]["parts"] == [opener, peak]
    assert rig.run_tool("set_show", {"playlist_id": playlist_id, "set_id": created["set_id"]})["set"]["parts"] == [
        opener,
        peak,
    ]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("set_list", {}),
        ("set_show", {"playlist_id": "pl", "set_id": True}),
        ("set_create", {"playlist_id": "pl", "name": " "}),
        ("set_create", {"playlist_id": "pl", "name": "x", "parts": [1], "from_play_order": "a"}),
        ("set_update_parts", {"playlist_id": "pl", "set_id": 1, "parts": []}),
        ("set_target", {"playlist_id": "pl"}),
        ("set_target", {"playlist_id": "pl", "target_s": 60 * 3600}),
        ("set_skip", {"playlist_id": "pl", "stable_id": "oj-001", "skipped": "yes"}),
    ],
)
def test_bad_arguments_fail_before_any_call(rig: OjRig, name: str, args: dict[str, object]) -> None:
    """[if] a set tool gets a missing, wrong-typed or out-of-range argument [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("set_list", {}),
        ("set_show", {}),
        ("set_create", {"name": "Lost"}),
        ("set_target", {"target_s": 3600}),
        ("set_skip", {"stable_id": "oj-001", "skipped": True}),
    ],
)
def test_an_unknown_playlist_fails_engine_error_naming_404(rig: OjRig, name: str, args: dict[str, object]) -> None:
    """[if] the playlist id is unknown [then] the tool fails with engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, {"playlist_id": "no-such-playlist", **args})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


def test_writes_are_confirm_gated_and_reads_are_read() -> None:
    """[if] a set write is not confirm-gated [then] OJ changes a set without the user's approval, [else stop]."""
    gates = {spec.name: spec.gate for spec in TOOLS}
    assert gates == {
        "set_list": "read",
        "set_show": "read",
        "set_create": "confirm",
        "set_play": "confirm",
        "set_build": "confirm",
        "set_update_parts": "confirm",
        "set_target": "confirm",
        "set_skip": "confirm",
    }
