"""OJ's play_history against a real engine on loopback over a seeded set event store.

The app binds ``/api/play-analytics`` to the global ``SETS_DB`` at import, so each rig here swaps in a router
bound to a temp ``sets.db`` (written through ``SetsState``, the recorder's own writer) and never reads the real one.

[if] play_history floods the model or reads the wrong store [then] OJ answers "most played" from noise, [else stop].
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.api import get_agent_tools
from apps.engine_core.assistant.oj_tools.history import MAX_LIMIT, ROW_FIELDS
from apps.play_analytics.http import create_router
from apps.sets.state import Event, SetsState
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: (session, wall clock, track, audible seconds or None for an imported row); oj-h1 three plays, oj-h2 two.
PLAYS: tuple[tuple[str, str, str, float | None], ...] = (
    ("oj-set-1", "2026-11-01T21:00:00+00:00", "oj-h1", 240.0),
    ("oj-set-1", "2026-11-01T21:05:00+00:00", "oj-h2", 240.0),
    ("oj-set-1", "2026-11-01T21:10:00+00:00", "oj-h3", None),
    ("oj-set-1", "2026-11-01T21:15:00+00:00", "oj-h4", 240.0),
    ("oj-set-2", "2026-11-08T22:00:00+00:00", "oj-h1", 240.0),
    ("oj-set-2", "2026-11-08T22:05:00+00:00", "oj-h5", 240.0),
    ("oj-set-2", "2026-11-08T22:10:00+00:00", "oj-h2", 240.0),
    ("oj-set-2", "2026-11-08T22:15:00+00:00", "oj-h6", 240.0),
    ("oj-set-2", "2026-11-08T22:20:00+00:00", "oj-h1", 240.0),
    ("oj-set-2", "2026-11-08T22:25:00+00:00", "oj-h7", 12.0),
)


def _seed_sets_db(db: Path) -> None:
    store = SetsState(db)
    store.open_session("oj-set-1", capture_device="BlackHole 2ch", started_at="2026-11-01T20:55:00+00:00")
    store.end_session("oj-set-1", ended_at="2026-11-01T22:00:00+00:00")
    store.open_session("oj-set-2", capture_device="BlackHole 2ch", started_at="2026-11-08T21:55:00+00:00")
    for index, (session, wall_clock, stable_id, audible_s) in enumerate(PLAYS):
        value = {"title": f"Title {stable_id}", "artist": f"Artist {stable_id}"}
        store.record_event(
            Event(
                session_id=session,
                timestamp_s=float(index * 300),
                wall_clock=wall_clock,
                action="track_loaded",
                source="opendj_decks" if audible_s is not None else "rb_history",
                deck="1",
                track_stable_id=stable_id,
                value={**value, **({"audible_s": audible_s} if audible_s is not None else {})},
            )
        )


@contextmanager
def _history_rig(tmp_path: Path, sets_db: Path) -> Iterator[OjRig]:
    """The OJ rig with /api/play-analytics bound to ``sets_db`` instead of the global SETS_DB."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("apps.webui.server.app_wiring.play_analytics_router", create_router(db_path=sets_db))
        with oj_rig(tmp_path) as running:
            yield running


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    root = tmp_path_factory.mktemp("oj-history")
    _seed_sets_db(root / "sets.db")
    with _history_rig(root, root / "sets.db") as running:
        yield running


def test_limit_5_answers_at_most_5_trimmed_rows_most_played_first(rig: OjRig) -> None:
    """[if] play_history is called with limit 5 [then] at most 5 rows come back, each with only the trimmed fields, [else stop]."""
    result = rig.run_tool("play_history", {"limit": 5})
    items = result["items"]
    assert len(items) == 5
    assert all(tuple(item) == ROW_FIELDS for item in items)
    assert items[0] == {
        "stable_id": "oj-h1",
        "title": "Title oj-h1",
        "artist": "Artist oj-h1",
        "play_count": 3,
        "last_played_at": "2026-11-08T22:20:00+00:00",
    }
    assert [item["stable_id"] for item in items[:2]] == ["oj-h1", "oj-h2"]
    assert result["summary"] == {"sessions": 2, "plays": 9, "unique_tracks": 6, "plays_below_min_audible": 1}
    assert result["more"] is True


def test_min_audible_s_0_counts_the_short_audition(rig: OjRig) -> None:
    """[if] play_history passes min_audible_s 0 [then] the 12 s audition counts and nothing is filtered, [else stop]."""
    result = rig.run_tool("play_history", {"min_audible_s": 0})
    assert result["min_audible_s"] == 0
    assert "oj-h7" in [item["stable_id"] for item in result["items"]]
    assert result["summary"]["plays_below_min_audible"] == 0
    assert result["more"] is False


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": MAX_LIMIT + 1}, {"limit": True}, {"min_audible_s": -1}])
def test_bad_arguments_fail_invalid_arguments_before_any_request(args: dict[str, object]) -> None:
    """[if] limit is 0, above the route maximum or not a number [then] it fails invalid_arguments, never engine_unreachable, [else stop]."""
    spec = {tool.name: tool for tool in get_agent_tools()}["play_history"]
    unreachable = ToolContext(base_url="http://127.0.0.1:9", audible=False)
    with pytest.raises(ToolFailure) as caught:
        asyncio.run(spec.run(unreachable, args))
    assert caught.value.code == "invalid_arguments"


def test_the_agent_route_lists_play_history_with_gate_read() -> None:
    """[if] the agent tool list lacks play_history or gates it above read [then] OJ cannot see history unasked, [else stop]."""
    assert {tool.name: tool.gate for tool in get_agent_tools()}["play_history"] == "read"


def test_no_recorded_set_fails_engine_error_naming_503(tmp_path: Path) -> None:
    """[if] the event store does not exist yet [then] play_history fails engine_error naming 503, not an empty success, [else stop]."""
    with _history_rig(tmp_path, tmp_path / "missing-sets.db") as running, pytest.raises(ToolFailure) as caught:
        running.run_tool("play_history", {})
    assert caught.value.code == "engine_error"
    assert "503" in caught.value.message
