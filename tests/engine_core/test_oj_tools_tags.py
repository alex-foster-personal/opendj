"""OJ's tag_list, tag_create, tag_assign and tag_unassign against a real engine on loopback (oj_tool_rig).

[if] a tag tool drops a track's other tags or reports a removal that never happened [then] OJ corrupts My Tags, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.core_tools import OJ_UNDO_SESSION
from tests.engine_core.oj_tool_rig import OjRig, oj_rig


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    """One engine for the tests that write nothing."""
    with oj_rig(tmp_path_factory.mktemp("oj-tags")) as running:
        yield running


def _tags(rig: OjRig, stable_id: str) -> list[str]:
    return rig.run_tool("track_get", {"stable_id": stable_id})["track"]["tags"]


def _all_tags(rig: OjRig) -> dict[str, list[str]]:
    return {stable_id: _tags(rig, stable_id) for stable_id in ("oj-001", "oj-002", "oj-003")}


def _catalog(rig: OjRig) -> dict[str, str]:
    """Every tag the engine's catalog lists, name to type, read straight from the engine."""
    answer = httpx.get(f"{rig.base_url}/api/v1/mytags/catalog").raise_for_status().json()
    return {row["name"]: row["type"] for row in answer["tags"]}


def _assign_without_undo_session(rig: OjRig, stable_ids: list[str], tag: str) -> dict[str, object]:
    """The ETag-checked assign as a bare HTTP client sends it, with no X-Undo-Session, projected as tag_assign does."""
    etags = {
        stable_id: httpx.get(f"{rig.base_url}/api/v1/tracks/{stable_id}").raise_for_status().headers["ETag"]
        for stable_id in stable_ids
    }
    body = {"stable_ids": stable_ids, "expected_etags": etags, "add": [tag]}
    answer = httpx.post(f"{rig.base_url}/api/v1/mytags/assign", json=body).raise_for_status().json()
    tracks = [{"stable_id": row["stable_id"], "tags": row["tags"]} for row in answer["results"]]
    return {"tag": tag, "applied_count": answer["applied_count"], "tracks": tracks}


def test_tag_list_counts_every_tag_the_tracks_carry(rig: OjRig) -> None:
    """[if] OJ lists My Tags on the seed [then] each tag comes back once with its track count, [else stop]."""
    assert rig.run_tool("tag_list", {}) == {
        "tags": [
            {"name": "deep-house", "track_count": 2},
            {"name": "opener", "track_count": 1},
            {"name": "techno", "track_count": 1},
        ]
    }


def test_tagging_two_tracks_warmup_keeps_their_other_tags(tmp_path: Path) -> None:
    """[if] OJ tags two tracks "warmup" [then] both carry it, their other tags stay and the third track is untouched, [else stop]."""
    with oj_rig(tmp_path) as rig:
        result = rig.run_tool("tag_assign", {"stable_ids": ["oj-001", "oj-002"], "tag": "warmup"})
        assert result["applied_count"] == 2
        assert _all_tags(rig) == {
            "oj-001": ["deep-house", "warmup"],
            "oj-002": ["techno", "warmup"],
            "oj-003": ["deep-house", "opener"],
        }
        assert {"name": "warmup", "track_count": 2} in rig.run_tool("tag_list", {})["tags"]


def test_unassigning_a_tag_one_track_lacks_fails_and_changes_nothing(tmp_path: Path) -> None:
    """[if] OJ unassigns techno from a track without it and one with it [then] it fails invalid_arguments, nothing changes, [else stop]."""
    with oj_rig(tmp_path) as rig:
        before = _all_tags(rig)
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("tag_unassign", {"stable_ids": ["oj-001", "oj-002"], "tag": "techno"})
        assert caught.value.code == "invalid_arguments"
        assert "oj-001" in caught.value.message and "oj-002" not in caught.value.message
        assert _all_tags(rig) == before


def test_unassign_removes_only_that_tag(tmp_path: Path) -> None:
    """[if] OJ unassigns deep-house from both tracks carrying it [then] only deep-house goes, opener stays, [else stop]."""
    with oj_rig(tmp_path) as rig:
        result = rig.run_tool("tag_unassign", {"stable_ids": ["oj-001", "oj-003"], "tag": "deep-house"})
        assert result["tracks"] == [{"stable_id": "oj-001", "tags": []}, {"stable_id": "oj-003", "tags": ["opener"]}]
        assert _tags(rig, "oj-002") == ["techno"]


def test_an_unknown_track_fails_engine_error_naming_404_and_writes_nothing(tmp_path: Path) -> None:
    """[if] tag_assign names an unknown track beside a real one [then] it fails engine_error naming 404, no track changes, [else stop]."""
    with oj_rig(tmp_path) as rig:
        before = _all_tags(rig)
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("tag_assign", {"stable_ids": ["oj-001", "oj-404"], "tag": "warmup"})
        assert caught.value.code == "engine_error" and "404" in caught.value.message
        assert _all_tags(rig) == before


@pytest.mark.parametrize(
    "args",
    [
        {"stable_ids": [], "tag": "warmup"},
        {"stable_ids": ["oj-001", "oj-001"], "tag": "warmup"},
        {"stable_ids": [f"t-{n}" for n in range(101)], "tag": "warmup"},
        {"stable_ids": "oj-001", "tag": "warmup"},
        {"stable_ids": ["oj-001"], "tag": " "},
    ],
)
def test_bad_arguments_fail_before_any_call(rig: OjRig, args: dict[str, object]) -> None:
    """[if] tag_assign gets no ids, a repeated id, over 100 ids, a bare string or a blank tag [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("tag_assign", args)
    assert caught.value.code == "invalid_arguments"


def test_tag_list_is_read_and_every_write_needs_confirm(rig: OjRig) -> None:
    """[if] the tag tools are registered [then] tag_list is gate read and tag_create, tag_assign, tag_unassign are confirm, [else stop]."""
    gates = {name: rig.tool(name).gate for name in ("tag_list", "tag_create", "tag_assign", "tag_unassign")}
    assert gates == {"tag_list": "read", "tag_create": "confirm", "tag_assign": "confirm", "tag_unassign": "confirm"}


def test_creating_a_tag_that_exists_as_another_type_fails_engine_error_naming_409(tmp_path: Path) -> None:
    """[if] OJ creates techno as a vibe tag while it exists as a general tag [then] the engine's 409 is engine_error, [else stop]."""
    with oj_rig(tmp_path) as rig:
        tag_type = {"id": "vibe", "label": "Vibes", "singular": "Vibe"}
        rig.run_tool("library_write", {"method": "POST", "path": "/api/v1/tag-types", "body": tag_type})
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool("tag_create", {"name": "techno", "type": "vibe"})
        assert caught.value.code == "engine_error" and "409" in caught.value.message
        assert _catalog(rig)["techno"] == "general"


def test_a_created_tag_is_listed_and_oj_undo_removes_it(tmp_path: Path) -> None:
    """[if] OJ creates peak-time [then] the catalog lists it and POST /api/v1/undo on OJ's session alone removes it, [else stop]."""
    with oj_rig(tmp_path) as rig:
        created = rig.run_tool("tag_create", {"name": "peak-time"})
        assert created["name"] == "peak-time" and created["type"] == "general" and created["undo_id"]
        assert _catalog(rig)["peak-time"] == "general"
        other = httpx.post(f"{rig.base_url}/api/v1/undo", headers={"X-Undo-Session": "webui-other"})
        assert other.status_code == 404 and "peak-time" in _catalog(rig)
        undone = rig.run_tool("library_write", {"method": "POST", "path": "/api/v1/undo"})
        assert undone == {"undo_id": created["undo_id"], "op": "tag.create"}
        assert "peak-time" not in _catalog(rig)
        assert OJ_UNDO_SESSION.startswith("oj-")


def test_a_write_to_a_route_without_an_undo_session_answers_as_a_bare_client_does(tmp_path: Path) -> None:
    """[if] tag_assign writes a route that ignores X-Undo-Session [then] it answers as a header-free client does on the same seed, [else stop]."""
    with oj_rig(tmp_path / "oj") as oj, oj_rig(tmp_path / "bare") as bare:
        through_oj = oj.run_tool("tag_assign", {"stable_ids": ["oj-001", "oj-002"], "tag": "warmup"})
        assert through_oj == _assign_without_undo_session(bare, ["oj-001", "oj-002"], "warmup")
        assert _all_tags(oj) == _all_tags(bare)
