"""Set statistics over the recorded sets (issue #10385; same shape as /play-analytics over the play log).

Sums sets.db: how many sets, how many hours, how many kept plays, which tracks most. Plays are
counted by the tracklist's kept-play rule (`tracklist_export._iter_kept_track_events`), so a load
too short to count is not a play. Pure over the state; a route, a CLI verb and a stats strip can
share it.

Requirements (mini-PRD):
  / A session with no end time lasts until its last event.
    [if] an unfinished session counts zero hours while it has events [then] broken
  / top_tracks ranks by kept plays, ties by the most recent play.
    [if] a play dropped by the kept rule is counted [then] broken
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .soundcloud_export import _stable_id, _timestamp_s
from .state import SetsState
from .tracklist_export import _collect_events, _iter_kept_track_events

TOP_TRACKS = 20


@dataclass(frozen=True)
class TopTrack:
    stable_id: str
    plays: int


@dataclass(frozen=True)
class LongestSet:
    session_id: str
    hours: float


@dataclass(frozen=True)
class SetStats:
    sets: int = 0
    hours: float = 0.0
    tracks_played: int = 0
    distinct_tracks: int = 0
    top_tracks: list[TopTrack] = field(default_factory=list)
    sets_per_month: dict[str, int] = field(default_factory=dict)
    longest_set: LongestSet | None = None


def _hours(started: datetime, ended_at: str | None, events: list[dict[str, Any]]) -> float:
    if ended_at is not None:
        return max(0.0, (datetime.fromisoformat(ended_at) - started).total_seconds() / 3600)
    last = max((float(e.get("timestamp_s") or 0.0) for e in events), default=0.0)
    return last / 3600


def set_stats(state: SetsState, *, since: datetime | None = None, sets_root: Path | None = None) -> SetStats:
    """Totals over every recorded set that started at or after `since` (all sets when None)."""
    plays: Counter[str] = Counter()
    last_play: dict[str, tuple[datetime, float]] = {}
    per_month: Counter[str] = Counter()
    sets = 0
    hours = 0.0
    tracks_played = 0
    longest: LongestSet | None = None
    for session in state.list_sessions():
        started = datetime.fromisoformat(session.started_at)
        if since is not None and started < since:
            continue
        events = _collect_events(session.session_id, sets_root=sets_root, state=state)
        session_hours = _hours(started, session.ended_at, events)
        sets += 1
        hours += session_hours
        per_month[started.strftime("%Y-%m")] += 1
        if longest is None or session_hours > longest.hours:
            longest = LongestSet(session.session_id, session_hours)
        for event in _iter_kept_track_events(iter(events)):
            tracks_played += 1
            stable_id = _stable_id(event.get("track_stable_id"))
            if stable_id is None:
                continue
            plays[stable_id] += 1
            last_play[stable_id] = max(last_play.get(stable_id, (started, 0.0)), (started, _timestamp_s(event)))
    ranked = sorted(plays, key=lambda sid: (-plays[sid], -last_play[sid][0].timestamp(), -last_play[sid][1], sid))
    return SetStats(
        sets=sets,
        hours=hours,
        tracks_played=tracks_played,
        distinct_tracks=len(plays),
        top_tracks=[TopTrack(sid, plays[sid]) for sid in ranked[:TOP_TRACKS]],
        sets_per_month=dict(sorted(per_month.items())),
        longest_set=longest,
    )
