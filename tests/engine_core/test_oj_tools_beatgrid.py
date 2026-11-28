"""OJ's beatgrid_flags and beatgrid_flag_dismiss against a real engine on loopback (oj_tool_rig).

Verdicts are seeded with the grid-quality store's own writer (what a scan would have stored), so no
test parses a grid or starts a scan.

[if] beatgrid_flags misses a stored flag or dismiss hides the wrong track [then] OJ misreports dodgy grids, [else stop].
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, get_args

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.analysis_beatgrid.grid_quality import rule_version
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.engine_core.assistant.oj_tools.beatgrid import AVAILABILITY, GRID_CLASSES, ROW_FIELDS
from apps.webui.server import grid_quality_store
from apps.webui.server.grid_quality_store import StoredGridQuality
from apps.webui.server.routes.beatgrid_flags import Availability, GridClassFilter
from tests.engine_core.oj_tool_rig import SEEDED_AT, OjRig, oj_rig

#: Nothing listens here, so any request a tool sent would fail engine_unreachable, not invalid_arguments.
_NO_ENGINE = "http://127.0.0.1:9"
#: The rig's seed tracks have no audio file, so the present scope is empty; list every track.
_ALL = {"availability": "all"}


def _verdict(stable_id: str, grid_class: Any, uneven: int) -> StoredGridQuality:
    return StoredGridQuality(
        stable_id=stable_id,
        grid_source="rekordbox",
        grid_version=f"seed:{stable_id}",
        rule_version=rule_version(),
        grid_class=grid_class,
        reason=None,
        interval_count=600,
        uneven_interval_count=uneven,
        worst_deviation_ms=18.5 if uneven else 0.4,
        worst_at_sec=92.0,
        median_bpm=124.0,
        tempo_marker_count=1,
        steady_coverage=0.97,
        steady_on_line=0.9,
        steady_line_bpm=124.0,
        computed_at=SEEDED_AT,
    )


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    # The flag routes read rekordbox's config STATE_DB (tracks, and the grid-quality store beside it),
    # not the app's state_db_path, so point both config paths at this rig: never the machine's library.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rb_config, "STATE_DB", tmp_path / "state.db")
        patch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "no-master.db")
        with oj_rig(tmp_path) as running:
            grid_quality_store.upsert_many(
                [
                    _verdict("oj-001", "suspect", 340),
                    _verdict("oj-002", "ok", 0),
                    _verdict("oj-003", "variable_tempo", 12),
                ]
            )
            yield running


def _ids(result: dict[str, Any]) -> list[str]:
    return [item["stable_id"] for item in result["items"]]


def test_a_seeded_flag_is_listed_with_its_trimmed_numbers(rig: OjRig) -> None:
    """[if] a suspect verdict is stored for a track [then] beatgrid_flags lists that track with its numbers only, [else stop]."""
    result = rig.run_tool("beatgrid_flags", {**_ALL, "grid_class": "suspect"})
    assert _ids(result) == ["oj-001"]
    item = result["items"][0]
    assert set(item) == set(ROW_FIELDS)
    assert (item["title"], item["grid_class"], item["dismissed"], item["uneven_interval_count"]) == (
        "Night Drive",
        "suspect",
        False,
        340,
    )
    assert result["denominator"] == "all_tracks"
    assert result["tracks_in_scope"] == 3
    assert result["counts"] == {"ok": 1, "suspect": 1, "variable_tempo": 1, "unknown": 0, "dismissed": 0}
    assert result["more"] is False


def test_default_lists_both_flagged_classes_and_more_says_when_cut(rig: OjRig) -> None:
    """[if] OJ lists the default class with limit 1 [then] the suspect grid comes first and more is true, [else stop]."""
    assert _ids(rig.run_tool("beatgrid_flags", _ALL)) == ["oj-001", "oj-003"]
    cut = rig.run_tool("beatgrid_flags", {**_ALL, "limit": 1})
    assert (_ids(cut), cut["more"]) == (["oj-001"], True)


def test_dismissed_flag_leaves_the_default_list_and_stays_with_include_dismissed(rig: OjRig) -> None:
    """[if] OJ dismisses a flag [then] it is gone from the default list and present with include_dismissed, [else stop]."""
    answer = rig.run_tool("beatgrid_flag_dismiss", {"stable_id": "oj-001", "dismissed": True})
    assert (answer["stable_id"], answer["dismissed"]) == ("oj-001", True)
    assert answer["etag"]
    assert _ids(rig.run_tool("beatgrid_flags", _ALL)) == ["oj-003"]
    shown = rig.run_tool("beatgrid_flags", {**_ALL, "include_dismissed": True})
    assert {item["stable_id"]: item["dismissed"] for item in shown["items"]} == {"oj-003": False, "oj-001": True}
    assert shown["counts"]["dismissed"] == 1


def test_restoring_a_dismissed_flag_brings_it_back(rig: OjRig) -> None:
    """[if] OJ dismisses then restores a flag [then] the default list shows that track again, [else stop]."""
    rig.run_tool("beatgrid_flag_dismiss", {"stable_id": "oj-003", "dismissed": True})
    assert rig.run_tool("beatgrid_flag_dismiss", {"stable_id": "oj-003", "dismissed": False})["dismissed"] is False
    assert _ids(rig.run_tool("beatgrid_flags", _ALL)) == ["oj-001", "oj-003"]


def test_the_present_scope_is_the_default(rig: OjRig) -> None:
    """[if] beatgrid_flags gets no availability [then] it counts only tracks with audio here (none in the seed), [else stop]."""
    result = rig.run_tool("beatgrid_flags", {})
    assert (result["denominator"], result["tracks_in_scope"], result["items"]) == ("present", 0, [])


@pytest.mark.parametrize("args", [{}, {"dismissed": None}, {"dismissed": "true"}, {"dismissed": 1}])
def test_dismiss_without_a_boolean_dismissed_fails_before_any_request(args: dict[str, object]) -> None:
    """[if] beatgrid_flag_dismiss gets no or a non-boolean dismissed [then] it fails invalid_arguments, no engine listening, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool("beatgrid_flag_dismiss", {"stable_id": "oj-001", **args})
    assert caught.value.code == "invalid_arguments"
    assert "dismissed" in caught.value.message


@pytest.mark.parametrize(
    "args",
    [
        {"grid_class": "bad"},
        {"grid_class": 1},
        {"availability": "here"},
        {"include_dismissed": "yes"},
        {"limit": 0},
        {"limit": True},
    ],
)
def test_bad_list_arguments_fail_before_any_request(args: dict[str, object]) -> None:
    """[if] beatgrid_flags gets an unknown class or scope, a non-boolean flag or a bad limit [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        OjRig(base_url=_NO_ENGINE).run_tool("beatgrid_flags", args)
    assert caught.value.code == "invalid_arguments"


def test_an_unknown_track_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] beatgrid_flag_dismiss gets an unknown id [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("beatgrid_flag_dismiss", {"stable_id": "no-such/track", "dismissed": True})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


def test_the_tool_enums_are_the_route_literals() -> None:
    """[if] GRID_CLASSES or AVAILABILITY drifts from the route's query literals [then] OJ refuses a real class or sends a 422, [else stop]."""
    assert get_args(GridClassFilter) == GRID_CLASSES
    assert get_args(Availability) == AVAILABILITY


def test_dismiss_is_gated_confirm_and_the_list_is_read() -> None:
    """[if] beatgrid_flag_dismiss is not gated confirm [then] OJ hides flags without the user's approval, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert (gates["beatgrid_flags"], gates["beatgrid_flag_dismiss"]) == ("read", "confirm")


def test_rig_paths_are_isolated(rig: OjRig, tmp_path: Path) -> None:
    """[if] the rig left rekordbox's STATE_DB on the real library [then] these writes hit the user's tracks, [else stop]."""
    assert tmp_path / "state.db" == rb_config.STATE_DB
    assert grid_quality_store.store_path().parent == tmp_path
