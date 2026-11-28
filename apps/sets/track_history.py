"""Which recorded sets a track was played in (issue #10383; rekordbox History, behaviour mimicked).

Every `track_loaded` event carries `track_stable_id`, so the lookup is one pass over each session's
kept plays, by the same rule the tracklist uses (`tracklist_export._iter_kept_track_events`): a
play too short to count, or a reload of the track already on, is not a play. Ready for a route,
a CLI verb and a menu entry to call.

Requirements (mini-PRD):
  / Newest session first; a track kept twice in one session lists both plays in time order.
    [if] a session where the track was dropped by the kept-play rule is listed [then] broken
  / An empty or malformed stable id raises ValueError.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .soundcloud_export import _stable_id, _timestamp_s
from .state import SetsState
from .tracklist_export import _collect_events, _iter_kept_track_events, _numeric

_STABLE_ID = re.compile(r"^[^\s/\\]{1,128}$")


@dataclass(frozen=True)
class TrackPlay:
    session_id: str
    #: Wall clock of the play, as the timeline recorded it.
    played_at: str
    timestamp_s: float
    audible_s: float | None


@dataclass(frozen=True)
class SessionTrackPlay:
    position: int
    stable_id: str
    played_at: str
    timestamp_s: float
    deck: str | None
    source: str | None


def session_track_plays(
    session_id: str,
    *,
    state: SetsState,
    sets_root: Path | None = None,
) -> list[SessionTrackPlay]:
    """Collection-joinable kept plays, preserving the canonical timeline order and repeats."""
    plays: list[SessionTrackPlay] = []
    events = _collect_events(session_id, sets_root=sets_root, state=state)
    if any(not isinstance(event, dict) for event in events):
        raise ValueError("session timeline contains a non-object event")
    for event in _iter_kept_track_events(iter(events)):
        stable_id = _stable_id(event.get("track_stable_id"))
        if stable_id is None or not _STABLE_ID.fullmatch(stable_id):
            continue
        plays.append(
            SessionTrackPlay(
                position=len(plays) + 1,
                stable_id=stable_id,
                played_at=str(event.get("wall_clock") or ""),
                timestamp_s=_timestamp_s(event),
                deck=event.get("deck") if isinstance(event.get("deck"), str) else None,
                source=event.get("source") if isinstance(event.get("source"), str) else None,
            )
        )
    return plays


def sessions_with_track(stable_id: str, *, state: SetsState, sets_root: Path | None = None) -> list[TrackPlay]:
    """Every kept play of `stable_id`, newest session first, in time order within a session."""
    if not isinstance(stable_id, str) or not _STABLE_ID.match(stable_id):
        raise ValueError(f"stable_id must be a non-empty id with no spaces or slashes, got {stable_id!r}")
    plays: list[TrackPlay] = []
    sessions = sorted(state.list_sessions(), key=lambda s: (s.started_at, s.session_id), reverse=True)
    for session in sessions:
        events = _collect_events(session.session_id, sets_root=sets_root, state=state)
        for event in _iter_kept_track_events(iter(events)):
            if _stable_id(event.get("track_stable_id")) != stable_id:
                continue
            value = event.get("value")
            audible = _numeric(value.get("audible_s")) if isinstance(value, dict) else None
            plays.append(
                TrackPlay(session.session_id, str(event.get("wall_clock") or ""), _timestamp_s(event), audible)
            )
    return plays
