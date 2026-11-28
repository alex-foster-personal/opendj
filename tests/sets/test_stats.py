"""Set statistics over recorded sets (issue #10385).

[if] the stats miscount sets, hours or kept plays, rank a dropped play, or ignore since [then] a DJ reads wrong totals for their sets, [else stop].
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.sets.state import Event, SetsState
from apps.sets.stats import LongestSet, TopTrack, set_stats

HOT = "h" * 40


def _session(
    state: SetsState,
    session_id: str,
    started_at: str,
    hours: float,
    plays: list[tuple[str, float]],
    *,
    ended: bool = True,
) -> None:
    """A session `hours` long with one kept track_loaded per (stable_id, audible_s); audible under 30 s is dropped."""
    state.open_session(session_id, capture_device="test", started_at=started_at)
    for n, (stable_id, audible_s) in enumerate(plays):
        state.record_event(
            Event(
                session_id=session_id,
                timestamp_s=n * 60.0,
                wall_clock=started_at,
                action="track_loaded",
                source="opendj_decks",
                deck="1",
                track_stable_id=stable_id,
                value={"audible_s": audible_s, "threshold_s": 30.0},
            )
        )
    if ended:
        ended_at = datetime.fromtimestamp(datetime.fromisoformat(started_at).timestamp() + hours * 3600, UTC)
        state.end_session(session_id, ended_at=ended_at.isoformat())


def _distinct(prefix: str, count: int) -> list[tuple[str, float]]:
    return [(f"{prefix}{i:02d}".ljust(40, "x"), 200.0) for i in range(count)]


@pytest.fixture
def state(tmp_path: Path) -> SetsState:
    return SetsState(db_path=tmp_path / "sets.db")


def test_three_sets_sum_hours_and_kept_plays(state: SetsState, tmp_path: Path) -> None:
    """[if] sets of 1 h, 2 h and 30 min hold 5, 8 and 2 kept plays [then] sets 3, hours 3.5, 15 plays and the 2 h set is longest, [else stop]."""
    _session(state, "one-hour", "2026-09-01T20:00:00+00:00", 1.0, _distinct("a", 5))
    _session(state, "two-hours", "2026-10-01T20:00:00+00:00", 2.0, _distinct("b", 8))
    _session(state, "half-hour", "2026-11-01T20:00:00+00:00", 0.5, _distinct("c", 2))
    stats = set_stats(state, sets_root=tmp_path)
    assert (stats.sets, stats.tracks_played, stats.distinct_tracks) == (3, 15, 15)
    assert stats.hours == pytest.approx(3.5)
    assert stats.longest_set == LongestSet("two-hours", pytest.approx(2.0))


def test_the_most_played_track_ranks_first_and_dropped_plays_do_not_count(state: SetsState, tmp_path: Path) -> None:
    """[if] one track has 3 kept plays, others 1, and one play was dropped [then] it ranks first and the drop is not counted, [else stop]."""
    _session(state, "s1", "2026-11-01T20:00:00+00:00", 1.0, [(HOT, 200.0), *_distinct("a", 1), (HOT, 5.0)])
    _session(state, "s2", "2026-11-02T20:00:00+00:00", 1.0, [(HOT, 200.0), *_distinct("b", 1), (HOT, 180.0)])
    stats = set_stats(state, sets_root=tmp_path)
    assert stats.top_tracks[0] == TopTrack(HOT, 3)
    assert stats.tracks_played == 5
    assert all(t.plays == 1 for t in stats.top_tracks[1:])


def test_since_keeps_later_sets_and_months_count_sets(state: SetsState, tmp_path: Path) -> None:
    """[if] since is after the first session [then] only later sessions count and sets_per_month has one key per month with sets, [else stop]."""
    _session(state, "sep", "2026-09-01T20:00:00+00:00", 1.0, _distinct("a", 1))
    _session(state, "oct-a", "2026-10-01T20:00:00+00:00", 1.0, _distinct("b", 1))
    _session(state, "oct-b", "2026-10-15T20:00:00+00:00", 1.0, _distinct("c", 1))
    _session(state, "nov", "2026-11-01T20:00:00+00:00", 1.0, _distinct("d", 1))
    stats = set_stats(state, since=datetime(2026, 9, 2, tzinfo=UTC), sets_root=tmp_path)
    assert stats.sets == 3
    assert stats.sets_per_month == {"2026-10": 2, "2026-11": 1}


def test_a_set_with_no_end_time_lasts_until_its_last_event(state: SetsState, tmp_path: Path) -> None:
    """[if] a session has no end time [then] it counts until its last event, [else stop]."""
    _session(state, "live", "2026-11-01T20:00:00+00:00", 0.0, _distinct("a", 31), ended=False)
    assert set_stats(state, sets_root=tmp_path).hours == pytest.approx(30 * 60 / 3600)
