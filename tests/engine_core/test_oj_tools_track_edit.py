"""OJ's track_update and tracks_bulk_edit against a real engine on loopback (oj_tool_rig).

[if] a track edit tool skips If-Match, writes on a stale etag or runs ungated [then] OJ silently overwrites the user's edits, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.webui.server.routes import tracks as tracks_routes
from tests.engine_core.oj_tool_rig import OjRig, SeedTrack, oj_rig

#: Nothing listens here, so any request a tool sent would fail engine_unreachable, not invalid_arguments.
_NO_ENGINE = "http://127.0.0.1:9"
_LIBRARY: tuple[SeedTrack, ...] = tuple(
    SeedTrack(f"edit-{n:03d}", f"Edit Track {n}", "Tamsin Quell", bpm=120.0 + n, rating=1) for n in range(1, 7)
)


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    # The track routes read rekordbox's config paths and the stems dir, not the app's
    # state_db_path, so point them at this rig: never the machine's own library.
    root = tmp_path_factory.mktemp("oj-track-edit")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rb_config, "STATE_DB", root / "state.db")
        patch.setattr(rb_config, "MASTER_PLAIN_DB", root / "no-master.db")
        patch.setattr(tracks_routes, "DEFAULT_STEMS_DIR", root / "stems")
        with oj_rig(root, tracks=_LIBRARY) as running:
            yield running


def _track(rig: OjRig, stable_id: str) -> dict[str, Any]:
    return rig.run_tool("track_get", {"stable_id": stable_id})["track"]


def _genres(rig: OjRig, *ids: str) -> list[str | None]:
    """Each track's genre as the library list shows it (the single-track row carries none)."""
    rows = rig.run_tool("library_search", {"q": "Edit Track", "bpm_min": 0, "limit": 50})["items"]
    by_id = {row["stable_id"]: row["genre"] for row in rows}
    return [by_id[stable_id] for stable_id in ids]


def test_track_update_sets_rating_4_with_no_etag_from_the_model(rig: OjRig) -> None:
    """[if] OJ sets rating 4 on one track and passes no etag [then] GET /tracks/{id} reports rating 4, [else stop]."""
    result = rig.run_tool("track_update", {"stable_id": "edit-001", "rating": 4})
    assert result["track"]["rating"] == 4
    assert isinstance(result["etag"], str) and result["etag"]
    assert _track(rig, "edit-001")["rating"] == 4


def test_track_update_sets_genre_and_tags_and_answers_a_trimmed_row(rig: OjRig) -> None:
    """[if] OJ sets a genre and adds a tag [then] the track reads both back and the answer carries only ROW_FIELDS, [else stop]."""
    result = rig.run_tool("track_update", {"stable_id": "edit-002", "genre": "Afro House", "tags_add": ["peak"]})
    assert set(result["track"]) == {"stable_id", "title", "artist", "rating", "comments", "notes", "tags"}
    assert _track(rig, "edit-002")["tags"] == ["peak"]
    assert _genres(rig, "edit-002") == ["Afro House"]


def test_tracks_bulk_edit_sets_the_genre_of_three_tracks(rig: OjRig) -> None:
    """[if] OJ bulk-edits the genre of three tracks [then] all three report the new genre, [else stop]."""
    ids = ["edit-003", "edit-004", "edit-005"]
    result = rig.run_tool("tracks_bulk_edit", {"stable_ids": ids, "genre": "Afro House"})
    assert result["applied_count"] == 3
    assert [row["stable_id"] for row in result["results"]] == ids
    assert _genres(rig, *ids) == ["Afro House"] * 3


@pytest.mark.parametrize("tool", ["track_update", "tracks_bulk_edit"])
def test_no_field_fails_invalid_arguments_before_any_request(tool: str) -> None:
    """[if] a track edit tool gets no field to change [then] it fails invalid_arguments with no engine listening, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool(tool, {"stable_id": "edit-001", "stable_ids": ["edit-001"]})
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("track_update", {"stable_id": "edit-001", "rating": 6}),
        ("track_update", {"stable_id": "edit-001", "rating": True}),
        ("track_update", {"stable_id": "edit-001", "genre": " "}),
        ("track_update", {"stable_id": "edit-001", "tags_add": "peak"}),
        ("track_update", {"rating": 3}),
        ("tracks_bulk_edit", {"rating": 3}),
        ("tracks_bulk_edit", {"stable_ids": ["a", "a"], "rating": 3}),
        ("tracks_bulk_edit", {"stable_ids": [f"t{n}" for n in range(101)], "rating": 3}),
        ("tracks_bulk_edit", {"stable_ids": ["a"], "etags": {"b": '"x"'}, "rating": 3}),
    ],
)
def test_bad_arguments_fail_before_any_request(tool: str, args: dict[str, object]) -> None:
    """[if] an edit tool gets an out-of-range rating, a blank text, a bad id list or a stray etag [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool(tool, args)
    assert caught.value.code == "invalid_arguments"


def test_track_update_on_a_stale_etag_fails_409_and_writes_nothing(rig: OjRig) -> None:
    """[if] a track changed since its etag was read [then] track_update fails engine_error naming 409 and the track keeps its value, [else stop]."""
    stale = rig.run_tool("track_get", {"stable_id": "edit-006"})["etag"]
    rig.run_tool("track_update", {"stable_id": "edit-006", "rating": 2})
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("track_update", {"stable_id": "edit-006", "etag": stale, "rating": 5})
    assert caught.value.code == "engine_error" and "409" in caught.value.message
    assert _track(rig, "edit-006")["rating"] == 2


def test_tracks_bulk_edit_with_one_stale_etag_writes_no_track(rig: OjRig) -> None:
    """[if] one of two bulk-edited tracks changed since its etag was read [then] the 409 is engine_error and neither track changes, [else stop]."""
    stale = rig.run_tool("track_get", {"stable_id": "edit-006"})["etag"]
    rig.run_tool("track_update", {"stable_id": "edit-006", "notes": "changed meanwhile"})
    before = _genres(rig, "edit-001", "edit-006")
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(
            "tracks_bulk_edit",
            {"stable_ids": ["edit-001", "edit-006"], "etags": {"edit-006": stale}, "genre": "Stale Write"},
        )
    assert caught.value.code == "engine_error" and "409" in caught.value.message
    assert _genres(rig, "edit-001", "edit-006") == before
    assert "Stale Write" not in before


def test_both_edit_tools_are_confirm_gated(rig: OjRig) -> None:
    """[if] a track edit tool is registered with a read gate [then] OJ writes the library without the user's approval, [else stop]."""
    assert {rig.tool(name).gate for name in ("track_update", "tracks_bulk_edit")} == {"confirm"}
