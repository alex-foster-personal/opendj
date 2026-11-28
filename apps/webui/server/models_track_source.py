"""LIBUX-16794: the Source column's wire shape, one entry per source of a track."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class TrackSourceOut(BaseModel):
    """Where a track was sourced from: the service and its source playlist.

    ``matched_by`` says how: ``isrc`` / ``artist_title`` / ``placeholder`` are
    stored rows (an import or the Spotify backfill); ``library`` (rekordbox)
    and ``folder`` (the file's own folder) are derived for a track with no
    stored source, and are never stored.
    """

    service: Literal["spotify", "soundcloud", "beatport", "bandcamp", "youtube", "itunes", "rekordbox", "local"]
    source_id: str
    name: str
    url: str | None
    matched_by: Literal["isrc", "artist_title", "placeholder", "library", "folder"]
