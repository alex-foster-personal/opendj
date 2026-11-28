"""Which recorded sets a track was played in (issue #10383).

[if] the history lists a dropped play, loses a repeat play, or puts the oldest set first [then] a DJ cannot trust it, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.sets.state import Event, SetsState
from apps.sets.track_history import TrackPlay, session_track_plays, sessions_with_track

pytestmark = pytest.mark.requirement("SET-15901")

T = "t" * 40
OTHER = "o" * 40


def _session(state: SetsState, session_id: str, started_at: str, plays: list[tuple[str, float, float]]) -> None:
    """Open a session and record one track_loaded event per (stable_id, timestamp_s, audible_s)."""
    state.open_session(session_id, capture_device="test", started_at=started_at)
    for stable_id, timestamp_s, audible_s in plays:
        state.record_event(
            Event(
                session_id=session_id,
                timestamp_s=timestamp_s,
                wall_clock=f"{started_at}+{timestamp_s:g}s",
                action="track_loaded",
                source="opendj_decks",
                deck="1",
                track_stable_id=stable_id,
                value={"title": stable_id[:1], "audible_s": audible_s, "threshold_s": 30.0},
            )
        )


@pytest.fixture
def state(tmp_path: Path) -> SetsState:
    return SetsState(db_path=tmp_path / "sets.db")


def test_kept_plays_come_back_newest_session_first(state: SetsState, tmp_path: Path) -> None:
    """[if] T was kept in sessions A and C and not loaded in B [then] the plays come back for C then A with timestamp_s and audible_s, [else stop]."""
    _session(state, "A", "2026-11-01T20:00:00+00:00", [(OTHER, 0.0, 200.0), (T, 300.0, 240.0)])
    _session(state, "B", "2026-11-02T20:00:00+00:00", [(OTHER, 0.0, 200.0)])
    _session(state, "C", "2026-11-03T20:00:00+00:00", [(T, 12.5, 180.0)])
    plays = sessions_with_track(T, state=state, sets_root=tmp_path)
    assert [(p.session_id, p.timestamp_s, p.audible_s) for p in plays] == [("C", 12.5, 180.0), ("A", 300.0, 240.0)]
    assert all(isinstance(p, TrackPlay) and p.played_at for p in plays)


def test_a_play_too_short_to_count_does_not_list_its_session(state: SetsState, tmp_path: Path) -> None:
    """[if] T was loaded in a session but the kept-play rule dropped it as too short [then] that session is not listed, [else stop]."""
    _session(state, "A", "2026-11-01T20:00:00+00:00", [(T, 0.0, 5.0), (OTHER, 5.0, 200.0)])
    _session(state, "B", "2026-11-02T20:00:00+00:00", [(T, 0.0, 120.0)])
    assert [p.session_id for p in sessions_with_track(T, state=state, sets_root=tmp_path)] == ["B"]


def test_two_kept_plays_in_one_session_are_both_listed_in_time_order(state: SetsState, tmp_path: Path) -> None:
    """[if] T was kept twice in one session [then] both plays are listed under that session in time order, [else stop]."""
    _session(state, "A", "2026-11-01T20:00:00+00:00", [(T, 10.0, 200.0), (OTHER, 400.0, 200.0), (T, 900.0, 150.0)])
    plays = sessions_with_track(T, state=state, sets_root=tmp_path)
    assert [(p.session_id, p.timestamp_s) for p in plays] == [("A", 10.0), ("A", 900.0)]


@pytest.mark.parametrize("bad", ["", "   ", "a b", "../x", 42])
def test_an_empty_or_malformed_stable_id_is_refused(state: SetsState, tmp_path: Path, bad: object) -> None:
    """[if] the stable id is empty or malformed [then] sessions_with_track raises ValueError, [else stop]."""
    with pytest.raises(ValueError, match="stable_id"):
        sessions_with_track(bad, state=state, sets_root=tmp_path)  # type: ignore[arg-type]


def test_session_projection_reuses_kept_rule_and_preserves_repeats(state: SetsState, tmp_path: Path) -> None:
    """[if] a set has short loads and reloads [then] only kept plays survive, [else stop]."""
    _session(
        state,
        "A",
        "2026-11-01T20:00:00+00:00",
        [(T, 0.0, 5.0), (T, 10.0, 100.0), (T, 20.0, 100.0), (OTHER, 30.0, 100.0), (T, 40.0, 100.0)],
    )
    plays = session_track_plays("A", state=state, sets_root=tmp_path)
    assert [(p.position, p.stable_id, p.timestamp_s) for p in plays] == [
        (1, T, 10.0),
        (2, OTHER, 30.0),
        (3, T, 40.0),
    ]
    assert plays[0].deck == "1" and plays[0].source == "opendj_decks"


def test_session_projection_omits_rows_without_usable_collection_ids(state: SetsState, tmp_path: Path) -> None:
    """[if] a kept row has no usable id [then] the projection omits it, [else stop]."""
    _session(state, "A", "2026-11-01T20:00:00+00:00", [("", 0.0, 100.0), ("bad/id", 1.0, 100.0), (T, 2.0, 100.0)])
    assert [p.stable_id for p in session_track_plays("A", state=state, sets_root=tmp_path)] == [T]
