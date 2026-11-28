"""OJ's typed playlist tools against a real engine on loopback (oj_tool_rig, and the agent loop for the gate).

[if] a playlist tool writes the wrong order, needs an etag from the model or runs unapproved [then] OJ breaks a set, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS, MODEL_ENV
from apps.engine_core.assistant.oj_tools import playlists
from apps.engine_core.assistant.upstream import (
    GATEWAY_URL_ENV,
    INSTALL_TOKEN_ENV,
    OPENROUTER_BASE_ENV,
    OPENROUTER_KEY_ENV,
)
from tests.engine_core.oj_tool_rig import OjRig, oj_rig
from tests.engine_core.test_assistant_agent import Upstream, call_frames, text_frames
from tests.engine_core.test_assistant_agent import rig as agent_rig

WRITE_TOOLS = (
    "playlist_create",
    "playlist_rename",
    "playlist_add_tracks",
    "playlist_remove_tracks",
    "playlist_reorder",
)


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-playlists")) as running:
        yield running


def _engine(rig: OjRig, path: str) -> httpx.Response:
    return httpx.get(f"{rig.base_url}/api/v1{path}", timeout=10.0)


def _stored_order(rig: OjRig, playlist_id: str) -> list[str]:
    response = _engine(rig, f"/playlists/{playlist_id}/tracks")
    assert response.status_code == 200, response.text
    return [row["stable_id"] for row in response.json()["tracks"]]


def _new_playlist(rig: OjRig, name: str, stable_ids: list[str]) -> str:
    playlist_id = rig.run_tool("playlist_create", {"name": name})["playlist_id"]
    rig.run_tool("playlist_add_tracks", {"playlist_id": playlist_id, "stable_ids": stable_ids})
    return playlist_id


def _playlist_names(base_url: str) -> set[str]:
    return {row["name"] for row in httpx.get(f"{base_url}/api/v1/playlists", timeout=10.0).json()}


def _names(rig: OjRig) -> set[str]:
    return _playlist_names(rig.base_url)


def test_create_then_add_two_tracks_stores_them_in_that_order(rig: OjRig) -> None:
    """[if] OJ creates a playlist and adds two tracks [then] GET /playlists/{id}/tracks lists them in that order, [else stop]."""
    created = rig.run_tool("playlist_create", {"name": "Warmup"})
    assert created["name"] == "Warmup" and created["track_count"] == 0
    added = rig.run_tool(
        "playlist_add_tracks", {"playlist_id": created["playlist_id"], "stable_ids": ["oj-002", "oj-001"]}
    )
    assert [row["stable_id"] for row in added["added"]] == ["oj-002", "oj-001"]
    assert _stored_order(rig, created["playlist_id"]) == ["oj-002", "oj-001"]

    listed = rig.run_tool("playlist_tracks", {"playlist_id": created["playlist_id"]})
    assert [row["stable_id"] for row in listed["items"]] == ["oj-002", "oj-001"]
    assert set(listed["items"][0]) == {"item_id", "stable_id", "title", "artist", "bpm", "key", "duration_ms"}
    assert listed["total"] == 2 and listed["next_offset"] is None and listed["etag"]


def test_rename_needs_no_etag_from_the_model(rig: OjRig) -> None:
    """[if] OJ renames a playlist with no etag [then] the name changes because the tool read the ETag itself, [else stop]."""
    playlist_id = _new_playlist(rig, "Old Name", ["oj-001"])
    renamed = rig.run_tool("playlist_rename", {"playlist_id": playlist_id, "name": "Peak Time"})
    assert renamed["name"] == "Peak Time" and renamed["etag"]
    assert "Peak Time" in _names(rig) and "Old Name" not in _names(rig)
    listed = rig.run_tool("playlist_list", {"name": "peak"})
    assert [row["name"] for row in listed["items"]] == ["Peak Time"]
    assert set(listed["items"][0]) == {"playlist_id", "name", "vendor", "track_count"}


def test_a_stale_etag_fails_engine_error_naming_409_and_changes_nothing(rig: OjRig) -> None:
    """[if] OJ renames with an etag a later write made stale [then] it fails engine_error naming 409, unretried, [else stop]."""
    playlist_id = _new_playlist(rig, "Stale Check", ["oj-001"])
    stale = rig.run_tool("playlist_tracks", {"playlist_id": playlist_id})["etag"]
    rig.run_tool("playlist_add_tracks", {"playlist_id": playlist_id, "stable_ids": ["oj-002"]})
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("playlist_rename", {"playlist_id": playlist_id, "name": "Never", "etag": stale})
    assert caught.value.code == "engine_error" and "409" in caught.value.message
    assert "Never" not in _names(rig)


def test_reorder_by_bpm_stores_the_bpm_order(rig: OjRig) -> None:
    """[if] OJ reorders a playlist by bpm [then] the stored order runs 122, 124, 140 BPM, [else stop]."""
    playlist_id = _new_playlist(rig, "By Tempo", ["oj-002", "oj-001", "oj-003"])
    saved = rig.run_tool("playlist_reorder", {"playlist_id": playlist_id, "by": "bpm"})
    assert saved["playlist_id"] == playlist_id and saved["etag"]
    assert _stored_order(rig, playlist_id) == ["oj-003", "oj-001", "oj-002"]


def test_reorder_by_explicit_item_ids_stores_that_order(rig: OjRig) -> None:
    """[if] OJ reorders by explicit item_ids [then] the stored order is exactly that list, [else stop]."""
    playlist_id = _new_playlist(rig, "Hand Order", ["oj-001", "oj-002"])
    items = rig.run_tool("playlist_tracks", {"playlist_id": playlist_id})["items"]
    reversed_ids = [row["item_id"] for row in reversed(items)]
    rig.run_tool("playlist_reorder", {"playlist_id": playlist_id, "item_ids": reversed_ids})
    assert _stored_order(rig, playlist_id) == ["oj-002", "oj-001"]


def test_remove_drops_the_entry_but_keeps_the_track_in_the_library(rig: OjRig) -> None:
    """[if] OJ removes a track from a playlist [then] it is gone from the playlist and still in the library, [else stop]."""
    playlist_id = _new_playlist(rig, "Trim Me", ["oj-001", "oj-003"])
    items = rig.run_tool("playlist_tracks", {"playlist_id": playlist_id})["items"]
    first = next(row["item_id"] for row in items if row["stable_id"] == "oj-001")
    removed = rig.run_tool("playlist_remove_tracks", {"playlist_id": playlist_id, "item_ids": [first]})
    assert removed["track_count"] == 1
    assert _stored_order(rig, playlist_id) == ["oj-003"]
    assert _engine(rig, "/tracks/oj-001").status_code == 200


def test_an_unknown_playlist_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] playlist_tracks gets an unknown playlist id [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("playlist_tracks", {"playlist_id": "no-such-playlist"})
    assert caught.value.code == "engine_error" and "404" in caught.value.message


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("playlist_create", {"name": " "}),
        ("playlist_add_tracks", {"playlist_id": "p", "stable_ids": []}),
        ("playlist_remove_tracks", {"playlist_id": "p", "item_ids": "i-1"}),
        ("playlist_reorder", {"playlist_id": "p"}),
        ("playlist_reorder", {"playlist_id": "p", "by": "bpm", "item_ids": ["i-1"]}),
        ("playlist_reorder", {"playlist_id": "p", "by": "mood"}),
        ("playlist_tracks", {"playlist_id": "p", "limit": 1000}),
    ],
)
def test_bad_arguments_fail_before_any_call(rig: OjRig, name: str, args: dict[str, Any]) -> None:
    """[if] a playlist tool gets a blank, empty, wrong-typed or conflicting argument [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"


def test_every_write_tool_is_gate_confirm_and_every_read_is_gate_read() -> None:
    """[if] a playlist write is not gate confirm [then] OJ edits a playlist the user never approved, [else stop]."""
    wired = {tool.name: tool.gate for tool in ALL_TOOLS}
    gates = {spec.name: wired[spec.name] for spec in playlists.TOOLS}
    assert gates == {"playlist_list": "read", "playlist_tracks": "read", **dict.fromkeys(WRITE_TOOLS, "confirm")}


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (OPENROUTER_KEY_ENV, OPENROUTER_BASE_ENV, GATEWAY_URL_ENV, INSTALL_TOKEN_ENV, MODEL_ENV):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_a_create_call_is_held_and_runs_only_once_approved(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the model calls playlist_create [then] nothing is created until the user approves the held call, [else stop]."""
    user = {"role": "user", "content": "make me a playlist called Afters"}
    upstream = Upstream(
        script=[
            call_frames(("c1", "playlist_create", json.dumps({"name": "Afters"}))),
            text_frames("Made Afters."),
        ]
    )
    with agent_rig(tmp_path, clean_env, upstream) as r:
        held = r.run([user])
        assert [event.type for event in held] == ["tier", "message", "tool_call", "confirm", "done"]
        assert held[2].gate == "confirm" and held[-1].reason == "needs_confirmation"
        assert "Afters" not in _playlist_names(r.engine)

        history = [user, *(e.message.model_dump(exclude_none=True) for e in held if e.type == "message")]
        events = r.run(history, approved=["c1"])
        result = next(event for event in events if event.type == "tool_result")
        assert result.ok is True and result.result["name"] == "Afters"
        assert "Afters" in _playlist_names(r.engine)
