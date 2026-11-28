"""Read an Apple Music ``Library.xml`` into an ``OpenDjLibrary`` (DJIMPORT-15955).

The export is an XML plist. This module parses it with stdlib ``plistlib``
(FMT_XML only), reuses ``file_uri_to_path`` and Unicode NFC paths, and maps
Name, Artist, Album, BPM, Rating (0-100 to 0-5), Play Count, Total Time,
Genre and Year. The master library, ``Distinguished Kind`` views, smart
playlists and tracks with no file Location are skipped and counted.
"""

from __future__ import annotations

import math
import plistlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from apps.adapters.m3u import file_uri_to_path
from apps.adapters.path_nfc import nfc
from apps.open_dj import OpenDjLibrary, Playlist, Track
from apps.open_dj.provenance import utc_mtime


class AppleMusicLibraryError(ValueError):
    """The file is not an iTunes or Apple Music Library XML plist."""


@dataclass(frozen=True)
class AppleMusicLibrary:
    """The ``OpenDjLibrary`` plus named skip counts."""

    library: OpenDjLibrary
    skipped: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class _RawPlaylist:
    key: str
    name: str
    parent_key: str | None
    is_folder: bool
    track_ids: tuple[str, ...]


def _skip_reason(entry: Mapping[str, Any]) -> str | None:
    if entry.get("Master"):
        return "master"
    if "Distinguished Kind" in entry:
        return "built_in"
    if "Smart Info" in entry or "Smart Criteria" in entry:
        return "smart"
    return None


def _rating_0_to_5(raw: object) -> int | None:
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    if value < 0:
        return 0
    if value > 100:
        return 5
    return value // 20


def _optional_text(raw: object) -> str:
    if raw is None:
        return ""
    return str(raw).strip()


def _track_extensions(track: Mapping[str, Any]) -> dict[str, Any]:
    extensions: dict[str, Any] = {}
    genre = _optional_text(track.get("Genre"))
    if genre:
        extensions["x_genre"] = genre
    year = track.get("Year")
    if year is not None and str(year).strip() not in ("", "0"):
        extensions["x_year"] = str(year).strip()
    return extensions


def _load_root(path: Path) -> dict[str, Any]:
    try:
        root = plistlib.loads(path.read_bytes(), fmt=plistlib.FMT_XML)
    except FileNotFoundError:
        raise
    except (plistlib.InvalidFileException, ValueError) as error:
        raise AppleMusicLibraryError(f"{path}: not a Library XML plist: {error}") from error
    if not isinstance(root, dict) or not isinstance(root.get("Tracks"), dict):
        raise AppleMusicLibraryError(f"{path}: not a Library XML plist: no Tracks dict")
    return root


def _read_tracks(
    tracks_dict: Mapping[str, Any],
    *,
    source_modified_at: Any,
    skipped: dict[str, int],
) -> dict[str, Track]:
    kept: dict[str, Track] = {}
    for raw_id, entry in tracks_dict.items():
        if not isinstance(entry, Mapping):
            continue
        tid = str(entry.get("Track ID", raw_id))
        location = entry.get("Location")
        if location is None or not str(location).strip():
            skipped["stream"] = skipped.get("stream", 0) + 1
            continue
        location_text = str(location)
        if not location_text.lower().startswith("file://"):
            skipped["stream"] = skipped.get("stream", 0) + 1
            continue
        bpm_raw = entry.get("BPM")
        bpm_val: float | None
        try:
            bpm_val = float(bpm_raw) if bpm_raw is not None else None
        except (TypeError, ValueError):
            bpm_val = None
        if bpm_val is not None and (bpm_val <= 0 or not math.isfinite(bpm_val)):
            bpm_val = None
        total_time = entry.get("Total Time")
        duration_ms: int | None
        try:
            duration_ms = int(total_time) if total_time is not None else None
        except (TypeError, ValueError):
            duration_ms = None
        play_raw = entry.get("Play Count")
        try:
            play_count = int(play_raw or 0)
        except (TypeError, ValueError):
            play_count = 0
        artist = _optional_text(entry.get("Artist"))
        kept[tid] = Track(
            track_id=tid,
            file_path=nfc(file_uri_to_path(location_text)),
            title=_optional_text(entry.get("Name")),
            artists=(artist,) if artist else (),
            album=_optional_text(entry.get("Album")),
            bpm=bpm_val,
            rating=_rating_0_to_5(entry.get("Rating")) if "Rating" in entry else None,
            duration_ms=duration_ms,
            play_count=play_count,
            extensions=_track_extensions(entry),
            source_modified_at=source_modified_at,
        )
    return kept


def _read_playlists(
    entries: object,
    kept_ids: set[str],
    skipped: dict[str, int],
) -> tuple[Playlist, ...]:
    if not isinstance(entries, list):
        return ()
    raws: list[_RawPlaylist] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        reason = _skip_reason(entry)
        if reason is not None:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        items = entry.get("Playlist Items") or []
        track_ids = tuple(str(item["Track ID"]) for item in items if isinstance(item, Mapping) and "Track ID" in item)
        parent = entry.get("Parent Persistent ID")
        raws.append(
            _RawPlaylist(
                key=str(entry.get("Playlist Persistent ID") or entry.get("Playlist ID") or entry.get("Name") or ""),
                name=str(entry.get("Name") or "Untitled"),
                parent_key=str(parent) if parent else None,
                is_folder=bool(entry.get("Folder")),
                track_ids=track_ids,
            )
        )
    folder_keys = {playlist.key for playlist in raws if playlist.is_folder}
    children: dict[str | None, list[_RawPlaylist]] = {}
    for playlist in raws:
        parent_key = playlist.parent_key if playlist.parent_key in folder_keys else None
        children.setdefault(parent_key, []).append(playlist)

    def to_playlist(playlist: _RawPlaylist) -> Playlist:
        nested = tuple(to_playlist(child) for child in children.get(playlist.key, ()))
        track_ids = () if playlist.is_folder else tuple(tid for tid in playlist.track_ids if tid in kept_ids)
        return Playlist(name=playlist.name, track_ids=track_ids, children=nested)

    return tuple(to_playlist(playlist) for playlist in children.get(None, ()))


def read_apple_music_library(path: Path) -> AppleMusicLibrary:
    """Assemble ``path`` (an Apple Music ``Library.xml`` export) into an ``OpenDjLibrary``."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Apple Music library not found at {path}")
    root = _load_root(path)
    skipped: dict[str, int] = {}
    tracks = _read_tracks(root["Tracks"], source_modified_at=utc_mtime(path), skipped=skipped)
    playlists = _read_playlists(root.get("Playlists", []), set(tracks), skipped)
    return AppleMusicLibrary(
        library=OpenDjLibrary(version="0.1", tracks=tuple(tracks.values()), playlists=playlists),
        skipped=skipped,
    )


__all__ = [
    "AppleMusicLibrary",
    "AppleMusicLibraryError",
    "read_apple_music_library",
]
