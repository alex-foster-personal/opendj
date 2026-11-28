"""Pure USB import selection and paths; execution and real-path checks belong to callers.

No files are probed or written here. The injected presence policy owns same-hash
checks. Lexical containment cannot establish safety through symlinks: an executor
must revalidate paths before opening or copying them.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

from apps.sync.usb.layout import path_segment_is_deck_safe, sanitise_segment
from apps.sync.usb.stick_model import StickLibrary, StickPlaylist, StickTrack

StickImportScope = Literal["stick", "playlists", "tracks"]
StickImportFileMode = Literal["copy", "reference"]
StickImportAction = Literal["copy", "skip_present", "reference"]


@dataclass(frozen=True)
class StickImportItem:
    track: StickTrack
    source: Path
    destination: Path
    action: StickImportAction


@dataclass(frozen=True)
class StickImportPlan:
    items: tuple[StickImportItem, ...]
    playlists: tuple[StickPlaylist, ...]


def plan_stick_import(
    library: StickLibrary,
    *,
    scope: StickImportScope,
    ids: Sequence[str],
    file_mode: StickImportFileMode = "copy",
    mount: Path,
    music_root: Path,
    present: Callable[[Path, Path], bool],
) -> StickImportPlan:
    """Select ordered tracks and plan copy/reference actions without performing import."""
    if scope not in ("stick", "playlists", "tracks"):
        raise ValueError(f"unknown import scope: {scope!r}")
    if file_mode not in ("copy", "reference"):
        raise ValueError(f"unknown import file mode: {file_mode!r}")
    tracks, playlists = _select_tracks(library, scope, ids)
    items: list[StickImportItem] = []
    for track in tracks:
        source = _source_path(track.file_path, mount)
        if file_mode == "reference":
            destination = source
            action: StickImportAction = "reference"
        elif file_mode == "copy":
            artist = sanitise_segment(track.artist or "Unknown Artist")
            album = sanitise_segment(track.album or "Unknown Album")
            _require_portable_segment(artist)
            _require_portable_segment(album)
            destination = music_root / artist / album / source.name
            action = "skip_present" if present(source, destination) else "copy"
        items.append(StickImportItem(track, source, destination, action))
    return StickImportPlan(tuple(items), playlists)


def _select_tracks(
    library: StickLibrary,
    scope: StickImportScope,
    ids: Sequence[str],
) -> tuple[tuple[StickTrack, ...], tuple[StickPlaylist, ...]]:
    tracks_by_id = {track.id: track for track in library.tracks}
    playlists_by_id = {playlist.id: playlist for playlist in library.playlists}
    playlists: tuple[StickPlaylist, ...] = ()
    selected_ids = tuple(dict.fromkeys(ids))
    if scope == "stick":
        if ids:
            raise ValueError("stick scope requires empty ids")
        playlists = library.playlists
        track_ids = tuple(track.id for track in library.tracks)
    elif scope == "playlists":
        for playlist_id in selected_ids:
            if playlist_id not in playlists_by_id:
                raise ValueError(f"unknown playlist id: {playlist_id!r}")
        playlists = tuple(playlists_by_id[playlist_id] for playlist_id in selected_ids)
        track_ids = tuple(dict.fromkeys(tid for playlist in playlists for tid in playlist.track_ids))
    elif scope == "tracks":
        track_ids = selected_ids
    for playlist in playlists:
        for track_id in playlist.track_ids:
            if track_id not in tracks_by_id:
                raise ValueError(f"playlist {playlist.id!r} names unknown track id: {track_id!r}")
    for track_id in track_ids:
        if track_id not in tracks_by_id:
            raise ValueError(f"unknown track id: {track_id!r}")
    return tuple(tracks_by_id[track_id] for track_id in track_ids), playlists


def _source_path(file_path: str, mount: Path) -> Path:
    relative = file_path.lstrip("/")
    parts = PurePosixPath(relative).parts
    if (
        not parts
        or "\x00" in file_path
        or "\\" in file_path
        or ".." in parts
        or file_path.endswith(("/", "/."))
        or PureWindowsPath(relative).drive
    ):
        raise ValueError(f"invalid stick file path: {file_path!r}")
    # Check every component so host-specific separators/drives cannot change the join.
    for part in parts:
        _require_portable_segment(part)
    return mount.joinpath(*parts)


def _require_portable_segment(segment: str) -> None:
    if (
        not path_segment_is_deck_safe(segment)
        or PureWindowsPath(segment).is_reserved()
        or any(ord(character) < 32 for character in segment)
    ):
        raise ValueError(f"unsafe path component or filename: {segment!r}")
