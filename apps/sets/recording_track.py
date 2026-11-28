"""Library track fields for a finished set recording (#10082), pure.

rekordbox adds every recorded file to the Collection when recording stops; Open DJ
mimics that. This module only decides what the new track is called: a title from
the local start time, the DJ as artist (``Open DJ`` when unset), a comment naming
the first and last track the set loaded, and the duration read from the WAV header.
Writing it to the library is a separate step.
"""

from __future__ import annotations

import wave
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any

from .soundcloud_export import iter_kept_plays

DEFAULT_ARTIST = "Open DJ"


@dataclass(frozen=True)
class RecordingTrack:
    title: str
    artists: tuple[str, ...]
    comment: str
    duration_ms: int


def _wav_duration_ms(wav_path: Path) -> int:
    with wave.open(str(wav_path), "rb") as wav:
        return round(wav.getnframes() * 1000 / wav.getframerate())


def _comment(timeline_events: Iterable[dict[str, Any]]) -> str:
    plays = list(iter_kept_plays(iter(timeline_events)))
    if not plays:
        return ""
    return f"First track: {plays[0].display_name}. Last track: {plays[-1].display_name}."


def recording_track_fields(
    *,
    started_at_utc: datetime,
    local_tz: tzinfo,
    timeline_events: Iterable[dict[str, Any]],
    wav_path: Path,
    dj_name: str | None,
) -> RecordingTrack:
    """The library fields for the recording at ``wav_path``."""
    if started_at_utc.tzinfo is None:
        raise ValueError("started_at_utc must be timezone-aware")
    local_start = started_at_utc.astimezone(local_tz)
    name = (dj_name or "").strip()
    return RecordingTrack(
        title=f"Set {local_start:%Y-%m-%d %H:%M}",
        artists=(name or DEFAULT_ARTIST,),
        comment=_comment(timeline_events),
        duration_ms=_wav_duration_ms(wav_path),
    )
