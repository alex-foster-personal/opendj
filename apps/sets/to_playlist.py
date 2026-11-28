"""Plan a playlist from one recorded set's kept plays (issue #10393; rekordbox History, Save as playlist).

A good set is the best playlist a DJ makes. This turns one recorded set into the ordered track list
a playlist would hold: kept plays by the tracklist's own rule, first-play order, repeats collapsed,
and tracks no longer in the library skipped and counted. It only plans; the route, CLI verb and
button create the playlist.

Requirements (mini-PRD):
  / Repeats collapse to the first play; tracks gone from the library are skipped and counted.
    [if] a track kept twice appears twice in the plan [then] broken
  / An empty or missing set is a named error, never an empty plan.
    [if] a session with no kept plays returns a plan [then] broken
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .soundcloud_export import _stable_id
from .state import SetsState
from .tracklist_export import _collect_events, _iter_kept_track_events


class SetPlaylistError(ValueError):
    """The set does not exist or has no kept plays to make a playlist from."""


@dataclass(frozen=True)
class PlaylistPlan:
    session_id: str
    name: str
    stable_ids: list[str] = field(default_factory=list)
    #: Distinct kept tracks left out because the library no longer has them.
    skipped: int = 0


def set_playlist_plan(
    session_id: str,
    *,
    state: SetsState,
    in_library: Callable[[str], bool],
    sets_root: Path | None = None,
) -> PlaylistPlan:
    """The playlist one recorded set makes, named `Set <local date> <start time>`."""
    session = state.get_session(session_id)
    if session is None:
        raise SetPlaylistError(f"set {session_id!r} not found")
    order: list[str] = []
    for event in _iter_kept_track_events(iter(_collect_events(session_id, sets_root=sets_root, state=state))):
        stable_id = _stable_id(event.get("track_stable_id"))
        if stable_id is not None and stable_id not in order:
            order.append(stable_id)
    if not order:
        raise SetPlaylistError(f"set {session_id!r} has no kept plays to make a playlist from")
    kept = [stable_id for stable_id in order if in_library(stable_id)]
    started = datetime.fromisoformat(session.started_at).astimezone()
    return PlaylistPlan(
        session_id=session_id,
        name=f"Set {started:%Y-%m-%d} {started:%H:%M}",
        stable_ids=kept,
        skipped=len(order) - len(kept),
    )
