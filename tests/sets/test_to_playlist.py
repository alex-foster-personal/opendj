"""Plan a playlist from one recorded set (issue #10393).

[if] the plan repeats a track, keeps one the library lost, or is empty for a missing set [then] Save as playlist is wrong, [else stop].
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from apps.sets.state import Event, SetsState
from apps.sets.to_playlist import PlaylistPlan, SetPlaylistError, set_playlist_plan

A, B, C = "a" * 40, "b" * 40, "c" * 40
STARTED = "2026-11-14T22:30:00+00:00"


def _set(state: SetsState, session_id: str, plays: list[tuple[str, float]]) -> None:
    state.open_session(session_id, capture_device="test", started_at=STARTED)
    for n, (stable_id, audible_s) in enumerate(plays):
        state.record_event(
            Event(
                session_id=session_id,
                timestamp_s=n * 240.0,
                wall_clock=STARTED,
                action="track_loaded",
                source="opendj_decks",
                deck="1",
                track_stable_id=stable_id,
                value={"audible_s": audible_s, "threshold_s": 30.0},
            )
        )


@pytest.fixture
def state(tmp_path: Path) -> SetsState:
    return SetsState(db_path=tmp_path / "sets.db")


def test_repeats_collapse_to_first_play_order(state: SetsState, tmp_path: Path) -> None:
    """[if] a set's kept plays are A, B, A, C [then] the plan's stable_ids are A, B, C, [else stop]."""
    _set(state, "s1", [(A, 200.0), (B, 200.0), (A, 200.0), (C, 200.0)])
    plan = set_playlist_plan("s1", state=state, in_library=lambda _sid: True, sets_root=tmp_path)
    local = datetime.fromisoformat(STARTED).astimezone()
    assert plan == PlaylistPlan("s1", f"Set {local:%Y-%m-%d} {local:%H:%M}", [A, B, C], 0)


def test_a_track_gone_from_the_library_is_skipped_and_counted(state: SetsState, tmp_path: Path) -> None:
    """[if] in_library is false for B [then] stable_ids are A, C and skipped is 1, [else stop]."""
    _set(state, "s1", [(A, 200.0), (B, 200.0), (A, 200.0), (C, 200.0)])
    plan = set_playlist_plan("s1", state=state, in_library=lambda sid: sid != B, sets_root=tmp_path)
    assert (plan.stable_ids, plan.skipped) == ([A, C], 1)


def test_an_empty_or_missing_set_is_a_named_error(state: SetsState, tmp_path: Path) -> None:
    """[if] the set has no kept plays or does not exist [then] SetPlaylistError is raised, not an empty plan, [else stop]."""
    _set(state, "short", [(A, 5.0)])
    with pytest.raises(SetPlaylistError, match="no kept plays"):
        set_playlist_plan("short", state=state, in_library=lambda _sid: True, sets_root=tmp_path)
    with pytest.raises(SetPlaylistError, match="not found"):
        set_playlist_plan("nope", state=state, in_library=lambda _sid: True, sets_root=tmp_path)
