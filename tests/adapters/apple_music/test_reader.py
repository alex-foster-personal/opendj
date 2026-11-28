"""Apple Music Library.xml reader (DJIMPORT-15955).

[if] a Library.xml has a track with Location, Name, Artist, Album, BPM 124, Rating 80, Play Count 7 and Total Time 215000 [then] read_apple_music_library returns an OpenDjLibrary whose Track has the decoded NFC file path, those values, rating == 4 and duration_ms == 215000, [else stop].
[if] the file has the master library, a Distinguished Kind view, a smart playlist, a folder with one child playlist, and a track with no Location (a stream) [then] the result has the folder with its child in order, skips the other three and the stream, and reports each skip in a named count, [else stop].
[if] the file is not an iTunes plist (no Tracks dict) [then] the reader raises a ValueError subclass naming the path, [else stop].
"""

from __future__ import annotations

import plistlib
import unicodedata
from pathlib import Path

import pytest

from apps.adapters.apple_music import AppleMusicLibraryError, read_apple_music_library
from apps.adapters.path_nfc import nfc

pytestmark = pytest.mark.requirement("DJIMPORT-15955")

_TRACK_PATH = "/fixture/Music/Night Drive.mp3"
_CAFE_NFD = unicodedata.normalize("NFD", "/fixture/Music/Cafe\u0301.mp3")


def _track(
    track_id: int,
    *,
    name: str,
    location: str | None,
    artist: str = "Example Artist",
    album: str = "Example Album",
    bpm: int | None = 124,
    rating: int | None = 80,
    play_count: int | None = 7,
    total_time: int | None = 215000,
    genre: str | None = "House",
    year: int | None = 2020,
) -> dict[str, object]:
    entry: dict[str, object] = {"Track ID": track_id, "Name": name}
    if artist is not None:
        entry["Artist"] = artist
    if album is not None:
        entry["Album"] = album
    if bpm is not None:
        entry["BPM"] = bpm
    if rating is not None:
        entry["Rating"] = rating
    if play_count is not None:
        entry["Play Count"] = play_count
    if total_time is not None:
        entry["Total Time"] = total_time
    if genre is not None:
        entry["Genre"] = genre
    if year is not None:
        entry["Year"] = year
    if location is not None:
        entry["Location"] = location
    return entry


def _playlist(
    name: str,
    persistent_id: str,
    *,
    playlist_id: int,
    track_ids: tuple[int, ...] = (),
    folder: bool = False,
    parent: str | None = None,
    master: bool = False,
    distinguished_kind: int | None = None,
    smart: bool = False,
) -> dict[str, object]:
    entry: dict[str, object] = {
        "Name": name,
        "Playlist ID": playlist_id,
        "Playlist Persistent ID": persistent_id,
        "All Items": True,
    }
    if folder:
        entry["Folder"] = True
    if parent is not None:
        entry["Parent Persistent ID"] = parent
    if master:
        entry["Master"] = True
    if distinguished_kind is not None:
        entry["Distinguished Kind"] = distinguished_kind
    if smart:
        entry["Smart Info"] = b"info"
        entry["Smart Criteria"] = b"criteria"
    if track_ids:
        entry["Playlist Items"] = [{"Track ID": tid} for tid in track_ids]
    return entry


def _write_library(path: Path, tracks: dict[str, dict[str, object]], playlists: list[dict[str, object]]) -> Path:
    payload = {
        "Major Version": 1,
        "Minor Version": 1,
        "Application Version": "1.0",
        "Tracks": tracks,
        "Playlists": playlists,
    }
    path.write_bytes(plistlib.dumps(payload, fmt=plistlib.FMT_XML))
    return path


def test_reader_maps_track_fields_and_decodes_nfc_location(tmp_path: Path) -> None:
    """[if] a Library.xml track with the documented fields is mis-read [then] fail, [else stop]."""
    xml_path = tmp_path / "Library.xml"
    location = "file://" + _CAFE_NFD.replace(" ", "%20")
    _write_library(
        xml_path,
        {
            "101": _track(
                101,
                name="Night Drive",
                location=location,
            )
        },
        [_playlist("Warmup", "PL01", playlist_id=10, track_ids=(101,))],
    )
    result = read_apple_music_library(xml_path)
    assert len(result.library.tracks) == 1
    track = result.library.tracks[0]
    assert track.file_path == nfc(unicodedata.normalize("NFD", "/fixture/Music/Cafe\u0301.mp3"))
    assert track.file_path == unicodedata.normalize("NFC", track.file_path)
    assert track.title == "Night Drive"
    assert track.artists == ("Example Artist",)
    assert track.album == "Example Album"
    assert track.bpm == 124
    assert track.rating == 4
    assert track.play_count == 7
    assert track.duration_ms == 215000
    assert track.extensions["x_genre"] == "House"
    assert track.extensions["x_year"] == "2020"


def test_reader_nests_folder_and_counts_skipped_lists_and_streams(tmp_path: Path) -> None:
    """[if] master, built-in, smart or stream entries are kept or skip counts are missing [then] fail, [else stop]."""
    xml_path = tmp_path / "Library.xml"
    file_uri = "file://" + _TRACK_PATH.replace(" ", "%20")
    _write_library(
        xml_path,
        {
            "101": _track(101, name="Night Drive", location=file_uri),
            "102": _track(102, name="On The Radio", location=None, artist="Stream", album="Live"),
        },
        [
            _playlist("Library", "MASTER", playlist_id=1, track_ids=(101, 102), master=True),
            _playlist("Music", "VIEW", playlist_id=2, track_ids=(101,), distinguished_kind=4),
            _playlist("Loved", "SMART", playlist_id=3, track_ids=(101,), smart=True),
            _playlist("Sets", "FOLDER01", playlist_id=4, folder=True),
            _playlist("Warmup", "PL01", playlist_id=5, track_ids=(101, 102), parent="FOLDER01"),
        ],
    )
    result = read_apple_music_library(xml_path)
    assert [track.track_id for track in result.library.tracks] == ["101"]
    assert len(result.library.playlists) == 1
    folder = result.library.playlists[0]
    assert folder.name == "Sets"
    assert folder.track_ids == ()
    assert len(folder.children) == 1
    child = folder.children[0]
    assert child.name == "Warmup"
    assert child.track_ids == ("101",)
    assert child.children == ()
    assert result.skipped == {"master": 1, "built_in": 1, "smart": 1, "stream": 1}


def test_reader_refuses_a_file_that_is_not_a_library_plist(tmp_path: Path) -> None:
    """[if] a non-plist or a plist without Tracks is accepted [then] fail, [else stop]."""
    html = tmp_path / "page.html"
    html.write_bytes(b"<html>nope</html>")
    with pytest.raises(AppleMusicLibraryError, match=str(html)) as html_exc:
        read_apple_music_library(html)
    assert isinstance(html_exc.value, ValueError)

    empty = tmp_path / "empty.plist"
    empty.write_bytes(plistlib.dumps({}, fmt=plistlib.FMT_XML))
    with pytest.raises(AppleMusicLibraryError, match=str(empty)) as empty_exc:
        read_apple_music_library(empty)
    assert "Tracks" in str(empty_exc.value)
    assert isinstance(empty_exc.value, ValueError)


def test_reader_names_a_missing_file(tmp_path: Path) -> None:
    """[if] a missing path is swallowed [then] fail, [else stop]."""
    missing = tmp_path / "missing.xml"
    with pytest.raises(FileNotFoundError, match=str(missing)):
        read_apple_music_library(missing)
