"""OJ's library_search and track_get against a real engine on loopback (oj_tool_rig).

[if] library_search drops a filter or track_get hides a 404 [then] OJ names tracks the user does not have, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools.search import _compact
from tests.engine_core.oj_tool_rig import OjRig, oj_rig


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-search")) as running:
        yield running


def _ids(result: dict[str, object]) -> list[str]:
    items = result["items"]
    assert isinstance(items, list)
    return [item["stable_id"] for item in items]


def test_q_and_bpm_min_return_only_the_matching_tracks(rig: OjRig) -> None:
    """[if] OJ searches q=night with bpm_min=130 [then] only the 140 BPM night track comes back, [else stop]."""
    result = rig.run_tool("library_search", {"q": "night", "bpm_min": 130})
    assert result["route"] == "/api/v1/tracks"
    assert _ids(result) == ["oj-002"]
    assert result["items"][0] == {
        "stable_id": "oj-002",
        "title": "Night Shift",
        "artist": "Oxide Lane",
        "bpm": 140.0,
        "key": None,
        "rating": 2,
        "tags": ["techno"],
        "genre": None,
        "duration_ms": 300_000,
        "loadable": False,
    }
    assert result["more"] is False


def test_q_alone_is_the_ranked_full_text_search(rig: OjRig) -> None:
    """[if] OJ searches q=night with no filter [then] both night tracks come back from /search with a match excerpt, [else stop]."""
    result = rig.run_tool("library_search", {"q": "night"})
    assert result["route"] == "/api/v1/search"
    assert sorted(_ids(result)) == ["oj-001", "oj-002"]
    assert all(item["match_context"] for item in result["items"])


def test_tag_and_rating_min_filter_without_q(rig: OjRig) -> None:
    """[if] OJ filters tag=deep-house with rating_min=5 [then] only the five-star deep-house track comes back, [else stop]."""
    assert _ids(rig.run_tool("library_search", {"tag": "deep-house", "rating_min": 5})) == ["oj-003"]


@pytest.mark.parametrize(
    "args",
    [{"bpm_min": "fast"}, {"bpm_min": 130, "bpm_max": 120}, {"rating_min": True}, {"limit": 500}, {"q": " "}],
)
def test_bad_arguments_fail_before_any_call(rig: OjRig, args: dict[str, object]) -> None:
    """[if] library_search gets a wrong type, a reversed range or an out-of-range limit [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("library_search", args)
    assert caught.value.code == "invalid_arguments"


def test_track_get_returns_the_whole_row_and_its_etag(rig: OjRig) -> None:
    """[if] track_get reads a seeded id [then] it answers that track's row and the engine's ETag, [else stop]."""
    result = rig.run_tool("track_get", {"stable_id": "oj-003"})
    assert result["track"]["title"] == "Morning Glass"
    assert result["track"]["tags"] == ["deep-house", "opener"]
    assert isinstance(result["etag"], str) and result["etag"]


def test_track_get_of_an_unknown_id_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] track_get gets an unknown id [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("track_get", {"stable_id": "no-such/track"})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


@pytest.mark.requirement("OJ-15336b")
@pytest.mark.parametrize(
    ("row", "loadable"),
    [
        ({"file_availability": "present"}, True),
        ({"file_availability": "absent", "has_remote_copy": True}, True),
        ({"file_availability": "absent", "has_remote_copy": False}, False),
        ({}, False),
    ],
)
def test_each_row_says_whether_a_deck_can_load_it_here(row: dict[str, object], loadable: bool) -> None:
    """[if] rows hide that a track is not on this computer [then] OJ proposes loads the engine refuses, [else stop]."""
    assert _compact({"stable_id": "x", **row})["loadable"] is loadable
