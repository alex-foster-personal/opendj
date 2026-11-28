"""`tracklist.json` entries from ordered track-load events (private-path-redacted section 6).

Entries keep stable id, title, artist, start sample and deck. This is the
structured replay source; SoundCloud and text exports keep their own formatting
in :mod:`apps.sets.tracklist_export`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .soundcloud_export import _optional_string, _stable_id


class TracklistEventError(ValueError):
    """A track-load event cannot become a replay tracklist entry."""


@dataclass(frozen=True, slots=True)
class TracklistEntry:
    stable_id: str
    title: str | None
    artist: str | None
    start_sample: int
    deck: str | None


def _start_sample(event: Mapping[str, Any], index: int) -> int:
    raw = event.get("sample")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise TracklistEventError(f"track event {index} needs a non-negative integer sample, got {raw!r}")
    return raw


def build_tracklist(events: Iterable[Mapping[str, Any]]) -> list[TracklistEntry]:
    """Return entries for ``track_loaded`` events ordered by start sample.

    Events at the same sample keep their original sequence order. An event
    without a stable id is rejected rather than emitted anonymously.
    """
    keyed: list[tuple[int, int, TracklistEntry]] = []
    for index, event in enumerate(events):
        if event.get("action") != "track_loaded":
            continue
        stable_id = _stable_id(event.get("track_stable_id"))
        if stable_id is None:
            raise TracklistEventError(f"track event {index} has no stable id")
        value = event.get("value") if isinstance(event.get("value"), Mapping) else {}
        sample = _start_sample(event, index)
        deck = event.get("deck")
        entry = TracklistEntry(
            stable_id=stable_id,
            title=_optional_string(value.get("title")),
            artist=_optional_string(value.get("artist")),
            start_sample=sample,
            deck=str(deck) if deck is not None else None,
        )
        keyed.append((sample, index, entry))
    return [entry for _sample, _index, entry in sorted(keyed, key=lambda item: (item[0], item[1]))]
