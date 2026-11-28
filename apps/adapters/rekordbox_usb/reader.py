"""Assemble a classic rekordbox USB export into an Open DJ library."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from stat import S_ISREG
from typing import Any

from apps.open_dj import BeatGridPoint, CuePoint, CueType, OpenDjLibrary, Playlist, Track
from apps.open_dj.provenance import utc_mtime
from apps.shared.harmonic import key_to_camelot
from apps.shared.rb_color_palette import color_index_to_rgb
from apps.sync.usb.pioneer.reader import read_export_pdb

_TRACK_COLOR_NAMES = {
    "red": (255, 0, 0),
    "orange": (255, 140, 0),
    "yellow": (255, 255, 0),
    "green": (0, 255, 0),
    "cyan": (0, 200, 255),
    "blue": (0, 0, 255),
    "magenta": (255, 0, 255),
    "white": (255, 255, 255),
}


@dataclass(frozen=True)
class RekordboxUsbRead:
    """The library and counted losses produced by a USB read."""

    library: OpenDjLibrary
    notes: dict[str, int] = field(default_factory=dict)


def read_rekordbox_usb(volume_root: Path) -> RekordboxUsbRead:
    """Read ``export.pdb`` and its per-track ANLZ files from a USB volume.

    ``volume_root`` is the mounted volume, not its ``PIONEER`` directory.
    The source tree is read only.
    """
    volume = Path(volume_root).resolve()
    data = read_export_pdb(volume)
    notes: dict[str, int] = defaultdict(int)
    source_modified_at = utc_mtime(Path(data["pdb_path"]))
    track_rows = data["tracks"]
    track_ids = {int(row["id"]) for row in track_rows}
    tracks = tuple(
        _track_from_row(
            row,
            data=data,
            volume=volume,
            source_modified_at=source_modified_at,
            notes=notes,
        )
        for row in track_rows
    )
    playlists = _read_playlists(
        data["playlists"],
        data["playlist_entries"],
        track_ids=track_ids,
        notes=notes,
    )
    return RekordboxUsbRead(
        library=OpenDjLibrary(version="0.1", tracks=tracks, playlists=playlists),
        notes=dict(notes),
    )


def _track_from_row(
    row: dict[str, Any],
    *,
    data: dict[str, Any],
    volume: Path,
    source_modified_at: datetime,
    notes: dict[str, int],
) -> Track:
    track_id = _track_id(int(row["id"]))
    extensions: dict[str, Any] = {}
    genre = row.get("genre")
    comment = row.get("comment")
    if genre:
        extensions["x_genre"] = genre
    if comment:
        extensions["x_comment"] = comment

    color_id = int(row.get("color_id") or 0)
    color_name = data["colors"].get(color_id, "")
    color_rgb = _track_color(
        color_name,
        color_id=color_id,
        extensions=extensions,
        notes=notes,
    )
    key_text = str(row.get("key") or "")
    key_camelot = _key_camelot(key_text, notes)
    file_path = _track_path(volume, row.get("path"))
    _count_location(file_path, notes)

    beats, cues, cue_colors = _read_analysis(
        volume=volume,
        analyze_path=str(row.get("analyze_path") or ""),
        track_id=track_id,
        notes=notes,
    )
    if cue_colors:
        extensions["x_rekordbox_usb_cue_colors"] = cue_colors
    return Track(
        track_id=track_id,
        file_path=str(file_path),
        title=str(row.get("title") or ""),
        artists=_artists(data, row),
        album=str(row.get("album") or ""),
        bpm=None if row.get("bpm") is None else float(row["bpm"]),
        key_camelot=key_camelot,
        rating=None if not row.get("rating") else int(row["rating"]),
        duration_ms=int(row["duration_s"]) * 1000,
        play_count=int(row.get("play_count") or 0),
        color_rgb=color_rgb,
        cues=cues,
        beats=beats,
        isrc=str(row["isrc"]) if row.get("isrc") else None,
        extensions=extensions,
        source_modified_at=source_modified_at,
    )


def _track_id(track_id: int) -> str:
    return f"rekordbox-usb:{track_id}"


def _artists(data: dict[str, Any], row: dict[str, Any]) -> tuple[str, ...]:
    artist = data["artists"].get(int(row.get("artist_id") or 0), row.get("artist") or "")
    return (str(artist),) if artist else ()


def _key_camelot(text: str, notes: dict[str, int]) -> str | None:
    if not text:
        return None
    try:
        return str(key_to_camelot(text))
    except ValueError:
        notes["key dropped: notation not recognised"] += 1
        return None


def _track_color(
    name: object,
    *,
    color_id: int,
    extensions: dict[str, Any],
    notes: dict[str, int],
) -> int | None:
    if not name and not color_id:
        return None
    raw = str(name or "")
    rgb = _TRACK_COLOR_NAMES.get(raw.casefold())
    if rgb is None:
        extensions["x_rekordbox_usb_color"] = {
            "id": color_id,
            "name": raw,
        }
        notes["color dropped: name not recognised"] += 1
        return None
    return _pack_rgb(rgb)


def _pack_rgb(rgb: tuple[int, int, int]) -> int:
    return (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]


def _track_path(volume: Path, raw_path: object) -> Path:
    raw = str(raw_path or "")
    if not raw or "\x00" in raw:
        raise ValueError(f"invalid rekordbox track path: {raw!r}")
    relative = PurePosixPath(raw.lstrip("/"))
    if not relative.parts or relative.parts[0] != "Contents" or ".." in relative.parts:
        raise ValueError(f"rekordbox track path is outside Contents: {raw!r}")
    contents = (volume / "Contents").resolve()
    if not contents.is_relative_to(volume):
        raise ValueError(f"rekordbox Contents directory escapes volume: {contents}")
    candidate = (volume.joinpath(*relative.parts)).resolve()
    if not candidate.is_relative_to(contents):
        raise ValueError(f"rekordbox track path escapes Contents: {raw!r}")
    return candidate


def _count_location(path: Path, notes: dict[str, int]) -> None:
    try:
        is_file = S_ISREG(path.stat().st_mode)
    except FileNotFoundError:
        notes["location dropped: file missing on stick"] += 1
        return
    if not is_file:
        notes["location dropped: path is not a file"] += 1


def _read_analysis(
    *,
    volume: Path,
    analyze_path: str,
    track_id: str,
    notes: dict[str, int],
) -> tuple[tuple[BeatGridPoint, ...], tuple[CuePoint, ...], dict[str, int]]:
    if not analyze_path:
        notes["analysis missing"] += 1
        return (), (), {}

    from apps.sync.usb.pioneer.anlz_track import (
        StickAnlzFileMissing,
        StickAnlzPathRefused,
        StickAnlzUnreadable,
        read_stick_track_analysis,
    )

    try:
        analysis = read_stick_track_analysis(
            volume_root=volume,
            analyze_path=analyze_path,
            points=400,
        )
    except StickAnlzFileMissing:
        notes["analysis missing"] += 1
        return (), (), {}
    except StickAnlzUnreadable:
        notes["analysis dropped: unreadable"] += 1
        return (), (), {}
    except StickAnlzPathRefused:
        notes["analysis dropped: path refused"] += 1
        return (), (), {}

    payload = analysis.payload
    for diagnostic in payload.get("unreadable_anlz") or ():
        notes[f"analysis unreadable: {diagnostic}"] += 1
    cues, cue_colors = _cues(payload, track_id=track_id, notes=notes)
    return _beats(payload), cues, cue_colors


def _beats(payload: dict[str, Any]) -> tuple[BeatGridPoint, ...]:
    grid = payload.get("beatgrid") or {}
    raw_beats = grid.get("beats") if isinstance(grid, dict) else None
    if not raw_beats:
        return ()
    points = [
        BeatGridPoint(
            position_ms=round(float(entry["t"]) * 1000.0),
            bpm=float(entry["bpm"]),
            terminal=False,
        )
        for entry in raw_beats
    ]
    if points:
        points[-1] = BeatGridPoint(
            position_ms=points[-1].position_ms,
            bpm=points[-1].bpm,
            terminal=True,
        )
    return tuple(points)


def _cues(
    payload: dict[str, Any],
    *,
    track_id: str,
    notes: dict[str, int],
) -> tuple[tuple[CuePoint, ...], dict[str, int]]:
    del track_id  # reserved for structured diagnostics in a future report type
    raw_cues = payload.get("cues") or ()
    memory_index = 0
    loop_index = 0
    result: list[CuePoint] = []
    unsupported_colors: dict[str, int] = {}
    for raw in raw_cues:
        kind = str(raw.get("kind") or "memory")
        slot = raw.get("slot")
        if kind == "hot_cue":
            cue_type: CueType = "hot"
            index = "ABCDEFGH".find(str(slot))
            index = max(index, 0)
        elif kind == "loop":
            cue_type = "loop"
            index = loop_index
            loop_index += 1
        else:
            cue_type = "memory"
            index = memory_index
            memory_index += 1

        in_ms = int(raw["in_ms"])
        out_ms = raw.get("out_ms")
        length_ms: int | None = None
        if raw.get("is_loop"):
            length = int(out_ms) - in_ms if out_ms is not None else 0
            if length > 0:
                length_ms = length
            else:
                notes["cue dropped: nonpositive loop length"] += 1

        color_index = raw.get("color_table_index")
        normalized_color_index = None if color_index is None else int(color_index)
        color_rgb = color_index_to_rgb(normalized_color_index)
        if normalized_color_index not in (None, 0) and color_rgb is None:
            notes["cue color dropped: palette index unsupported"] += 1
            key = f"{kind}:{slot or index}:{in_ms}"
            unsupported_colors[key] = normalized_color_index

        result.append(
            CuePoint(
                index=index,
                position_ms=in_ms,
                type=cue_type,
                name=str(raw.get("comment") or ""),
                color_rgb=None if color_rgb is None else _pack_rgb(color_rgb),
                length_ms=length_ms,
            )
        )

    # Keep unsupported raw values in the track extension while known colors
    # remain ordinary CuePoint data.
    if unsupported_colors:
        notes["cue colors stored as extension"] += len(unsupported_colors)
    return tuple(result), unsupported_colors


def _read_playlists(
    rows: list[dict[str, Any]],
    entries: list[dict[str, Any]],
    *,
    track_ids: set[int],
    notes: dict[str, int],
) -> tuple[Playlist, ...]:
    memberships: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        memberships[int(entry["playlist_id"])].append(entry)
    by_parent, by_id = _index_playlists(rows)
    _validate_playlist_parents(rows, by_id, by_parent)

    visiting: set[int] = set()
    result = _walk_playlists(
        parent_id=0,
        by_parent=by_parent,
        memberships=memberships,
        track_ids=track_ids,
        notes=notes,
        visiting=visiting,
    )
    _validate_playlist_reachability(rows, by_parent, by_id)
    return result


def _index_playlists(
    rows: list[dict[str, Any]],
) -> tuple[dict[int, list[tuple[int, dict[str, Any]]]], dict[int, dict[str, Any]]]:
    by_parent: dict[int, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    by_id: dict[int, dict[str, Any]] = {}
    for position, row in enumerate(rows):
        playlist_id = int(row["id"])
        if playlist_id in by_id:
            raise ValueError(f"duplicate playlist id {playlist_id}")
        by_id[playlist_id] = row
        by_parent[int(row.get("parent_id") or 0)].append((position, row))
    return by_parent, by_id


def _validate_playlist_parents(
    rows: list[dict[str, Any]],
    by_id: dict[int, dict[str, Any]],
    by_parent: dict[int, list[tuple[int, dict[str, Any]]]],
) -> None:
    for row in rows:
        parent_id = int(row.get("parent_id") or 0)
        if parent_id and parent_id not in by_id:
            raise ValueError(f"playlist {row['id']} has unknown parent {parent_id}")
        playlist_id = int(row["id"])
        if not bool(row.get("is_folder")) and by_parent.get(playlist_id):
            raise ValueError(f"playlist {playlist_id} is not a folder but has children")


def _walk_playlists(
    *,
    parent_id: int,
    by_parent: dict[int, list[tuple[int, dict[str, Any]]]],
    memberships: dict[int, list[dict[str, Any]]],
    track_ids: set[int],
    notes: dict[str, int],
    visiting: set[int],
) -> tuple[Playlist, ...]:
    siblings = sorted(
        by_parent.get(parent_id, ()),
        key=lambda pair: (int(pair[1].get("sort_order") or 0), pair[0]),
    )
    result: list[Playlist] = []
    for _, row in siblings:
        playlist_id = int(row["id"])
        if playlist_id in visiting:
            raise ValueError(f"playlist hierarchy contains a cycle at {playlist_id}")
        visiting.add(playlist_id)
        is_folder = bool(row.get("is_folder"))
        children = (
            _walk_playlists(
                parent_id=playlist_id,
                by_parent=by_parent,
                memberships=memberships,
                track_ids=track_ids,
                notes=notes,
                visiting=visiting,
            )
            if is_folder
            else ()
        )
        visiting.remove(playlist_id)
        member_ids = () if is_folder else _playlist_members(playlist_id, memberships, track_ids, notes)
        result.append(Playlist(name=str(row.get("name") or ""), track_ids=member_ids, children=children))
    return tuple(result)


def _playlist_members(
    playlist_id: int,
    memberships: dict[int, list[dict[str, Any]]],
    track_ids: set[int],
    notes: dict[str, int],
) -> tuple[str, ...]:
    ordered = sorted(memberships.get(playlist_id, ()), key=lambda entry: int(entry["entry_index"]))
    kept: list[str] = []
    for entry in ordered:
        track_id = int(entry["track_id"])
        if track_id not in track_ids:
            notes["playlist entry dropped: unknown track"] += 1
            continue
        kept.append(_track_id(track_id))
    return tuple(kept)


def _validate_playlist_reachability(
    rows: list[dict[str, Any]],
    by_parent: dict[int, list[tuple[int, dict[str, Any]]]],
    by_id: dict[int, dict[str, Any]],
) -> None:
    reachable: set[int] = set()
    pending = [int(row["id"]) for row in rows if int(row.get("parent_id") or 0) == 0]
    while pending:
        parent = pending.pop()
        if parent in reachable:
            continue
        reachable.add(parent)
        pending.extend(int(child[1]["id"]) for child in by_parent.get(parent, ()))
    if reachable != set(by_id):
        raise ValueError("playlist hierarchy is disconnected")


__all__ = ["RekordboxUsbRead", "read_rekordbox_usb"]
