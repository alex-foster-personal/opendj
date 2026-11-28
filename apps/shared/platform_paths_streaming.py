"""Streaming URI and non-local path classification for :mod:`apps.shared.platform_paths`."""

from __future__ import annotations

from typing import Literal

# ----- Streaming / non-local path classification --------------------------
#
# ONE prefix set and ONE URI test for the whole repo (T3b map D1). Before
# this, four copies disagreed: rb_vendor and crate_sync knew "soundcloud:"
# but not "http(s)://", rekordbox_db knew "http(s)://" but not
# "soundcloud:". Neither omission was deliberate -- both sets were just
# incomplete -- so the union is strictly more correct for every caller.
#
# Two predicates, because callers genuinely ask two different questions and
# collapsing them corrupts data in both directions (see the T3b commit body):
#   is_streaming_uri  -- "is this a streaming-service URI?"   ""/None -> False
#   is_unplayable_path -- "is there no local file here?"      ""/None -> True
STREAMING_PREFIXES: tuple[str, ...] = (
    "tidal:",
    "soundcloud:",
    "spotify:",
    "http://",
    "https://",
)


def is_streaming_uri(path: str | None) -> bool:
    """True iff ``path`` is a non-empty streaming-service URI.

    An empty/None path is NOT a streaming URI -- it is an absent path. Wire
    fields that report "this track streams" (the browser read model's
    ``is_streaming``) must use this, or a track with no FolderPath at all
    gets rendered as a Spotify row. Callers that also know ``file_exists``
    must use :func:`is_streaming_row` instead.
    """
    return bool(path) and str(path).startswith(STREAMING_PREFIXES)


StreamingProvider = Literal["spotify", "tidal", "soundcloud", "unknown"]


def streaming_provider(path: str | None) -> StreamingProvider | None:
    """Which service a streaming URI names, or ``None`` for a non-streaming path.

    ``http(s)://`` streams are real streams from no service this app brands,
    so they report ``"unknown"`` rather than ``None``. Listing rows carry this
    so a row with no rekordbox mapping (djay-only, locally imported), whose
    browser rb-meta never arrives, still shows its provider.
    """
    if not is_streaming_uri(path):
        return None
    uri = str(path)
    if uri.startswith("spotify:"):
        return "spotify"
    if uri.startswith("tidal:"):
        return "tidal"
    if uri.startswith("soundcloud:"):
        return "soundcloud"
    return "unknown"


def is_streaming_row(path: str | None, *, file_exists: bool) -> bool:
    """True iff ``path`` is a streaming URI and no local file resolved.

    Wire fields that claim a track streams (listing ``is_streaming``,
    rb-meta ``is_streaming``) must use this. A pathless or stale
    FolderPath with ``file_exists=true`` is a local row, not Spotify.
    """
    return (not file_exists) and is_streaming_uri(path)


def is_unplayable_path(path: str | None) -> bool:
    """True iff ``path`` names no local file: empty/None, or a streaming URI.

    This is the "skip it, there is nothing on disk" predicate. An empty path
    must answer True here, or callers build ``Path("")`` -- which is
    ``Path(".")``, an existing directory -- and classify a pathless track as
    a present local file.
    """
    return not path or is_streaming_uri(path)
