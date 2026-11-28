"""OJ's tracks_similar and genre_list against a real engine on loopback (oj_tool_rig).

Genre vectors and findings are seeded through the genre store's own writers
(``findings.put_vector``, ``findings.put_finding``); nothing runs inference or
calls a model. The rekordbox master path is pointed at the test dir so the
genre read can never open the real library.

[if] tracks_similar returns the track itself or untrimmed rows [then] OJ builds sets around the wrong tracks, [else stop].
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from apps.adapters.rekordbox import config as rb_config
from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.engine_core.assistant.oj_tools.search import ROW_FIELDS
from apps.genre_infer import findings
from apps.shared.state import db as state_db
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, SeedTrack, oj_rig

#: oj-003 sits closer to oj-001 than oj-002 does; oj-004 was never measured.
VECTORS: dict[str, dict[str, float]] = {
    "oj-001": {"Deep House": 0.9, "House": 0.1},
    "oj-002": {"Techno (Peak Time / Driving)": 0.9, "House": 0.1},
    "oj-003": {"Deep House": 0.7, "House": 0.3},
}
GENRES: dict[str, str] = {"oj-001": "Deep House", "oj-003": "Deep House"}
UNMEASURED = SeedTrack("oj-004", "Never Measured", "Nobody")
#: Nothing listens here: a tool that sent a request would fail engine_unreachable, not invalid_arguments.
DEAD_ENGINE = "http://127.0.0.1:9"


def _seed_genres(db: Path) -> None:
    conn = state_db.open_rw(db)
    try:
        findings.ensure_schema(conn)
        for stable_id, vector in VECTORS.items():
            findings.put_vector(conn, stable_id, findings.PROVIDER_JEV, vector)
        for stable_id, genre in GENRES.items():
            findings.put_finding(conn, findings.Finding(stable_id, "beatport", findings.STATUS_OK, genre, 0.9))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    root = tmp_path_factory.mktemp("oj-similar")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rb_config, "MASTER_PLAIN_DB", root / "no-master.db")
        with oj_rig(root, tracks=(*SEED_TRACKS, UNMEASURED)) as running:
            _seed_genres(root / "state.db")
            yield running


def _run_offline(rig: OjRig, name: str, args: dict[str, Any]) -> Any:
    ctx = ToolContext(base_url=DEAD_ENGINE, audible=False)
    return asyncio.run(rig.tool(name).run(ctx, args))


def test_tracks_similar_answers_trimmed_neighbours_closest_first_and_never_the_track(rig: OjRig) -> None:
    """[if] tracks_similar is called for a seeded track [then] rows come back trimmed and never include the track itself, [else stop]."""
    result = rig.run_tool("tracks_similar", {"stable_id": "oj-001"})
    assert result["stable_id"] == "oj-001"
    assert result["provider"] == findings.PROVIDER_JEV
    assert [item["stable_id"] for item in result["items"]] == ["oj-003", "oj-002"]
    for item in result["items"]:
        assert set(item) <= {*ROW_FIELDS, "score"}, sorted(set(item) - {*ROW_FIELDS, "score"})
    assert result["items"][0]["title"] == "Morning Glass"
    assert result["items"][0]["artist"] == "Tamsin Quell"
    assert result["items"][0]["score"] > result["items"][1]["score"]


def test_tracks_similar_limit_caps_the_rows(rig: OjRig) -> None:
    """[if] tracks_similar is called with limit 1 [then] only the closest neighbour comes back, [else stop]."""
    assert [
        item["stable_id"] for item in rig.run_tool("tracks_similar", {"stable_id": "oj-001", "limit": 1})["items"]
    ] == ["oj-003"]


@pytest.mark.parametrize("args", [{"stable_id": "oj-001", "limit": 0}, {"stable_id": "oj-001", "limit": 51}])
def test_tracks_similar_limit_out_of_range_fails_before_any_request(rig: OjRig, args: dict[str, Any]) -> None:
    """[if] limit is 0 or above 50 [then] the tool fails invalid_arguments before any request, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        _run_offline(rig, "tracks_similar", args)
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize("args", [{}, {"stable_id": " "}, {"stable_id": "oj-001", "limit": True}])
def test_tracks_similar_bad_id_or_limit_type_fails_before_any_request(rig: OjRig, args: dict[str, Any]) -> None:
    """[if] stable_id is missing or blank or limit is a boolean [then] the tool fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        _run_offline(rig, "tracks_similar", args)
    assert caught.value.code == "invalid_arguments"


@pytest.mark.parametrize("stable_id", ["oj-004", "no-such/track"])
def test_tracks_similar_of_an_unmeasured_or_unknown_track_fails_engine_error_naming_404(
    rig: OjRig, stable_id: str
) -> None:
    """[if] the track has no genre vector or does not exist [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("tracks_similar", {"stable_id": stable_id})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


def test_genre_list_counts_the_chosen_genre_per_track(rig: OjRig) -> None:
    """[if] genre_list reads three tracks, two Deep House and one untagged [then] it counts Deep House twice, [else stop]."""
    result = rig.run_tool("genre_list", {"stable_ids": ["oj-001", "oj-002", "oj-003", "oj-001"]})
    assert result == {
        "genres": [{"name": "Deep House", "count": 2}],
        "untagged": 1,
        "tracks": [
            {"stable_id": "oj-001", "genre": "Deep House"},
            {"stable_id": "oj-002", "genre": None},
            {"stable_id": "oj-003", "genre": "Deep House"},
        ],
    }


@pytest.mark.parametrize(
    "args", [{}, {"stable_ids": []}, {"stable_ids": "oj-001"}, {"stable_ids": [""]}, {"stable_ids": ["x"] * 51}]
)
def test_genre_list_bad_ids_fail_before_any_request(rig: OjRig, args: dict[str, Any]) -> None:
    """[if] genre_list gets no ids, a string, a blank id or over 50 ids [then] it fails invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        _run_offline(rig, "genre_list", args)
    assert caught.value.code == "invalid_arguments"


def test_genre_list_of_an_unknown_id_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] genre_list is given an id that is not a live track [then] it fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("genre_list", {"stable_ids": ["oj-001", "no-such-track"]})
    assert caught.value.code == "engine_error"
    assert "-> 404" in caught.value.message


def test_both_tools_are_listed_with_gate_read() -> None:
    """[if] the agent route lists genre_list or tracks_similar with a gate other than read [then] reads need approval, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert gates["genre_list"] == "read"
    assert gates["tracks_similar"] == "read"
