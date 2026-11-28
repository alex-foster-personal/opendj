"""Classic rekordbox USB reader tests.

[if] a USB export is read [then] tracks, cues and playlists survive, [else stop].
"""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from apps.adapters.rekordbox_usb import read_rekordbox_usb
from apps.open_dj.provenance import utc_mtime
from apps.open_dj.validate import validate_document
from apps.open_dj.wire import library_to_wire_document
from tests.sync.usb.anlz_bytes import pco2, pcob, pcp2, pcpt, pmai, pqtz, write_track
from tests.sync.usb.export_pdb_builder import PdbExport, PdbPlaylist, PdbTrack, write_export_pdb

pytestmark = pytest.mark.requirement("DJIMPORT-16154")


def _export() -> PdbExport:
    return PdbExport(
        tracks=(
            PdbTrack(
                id=11,
                title="First",
                file_path="/Contents/Artist/first.mp3",
                analyze_path="/PIONEER/USBANLZ/SHARED/ANLZ0000.DAT",
                artist_id=1,
                album_id=1,
                genre_id=1,
                key_id=1,
                color_id=1,
                tempo_x100=12850,
                duration_s=123,
                rating=4,
                play_count=6,
                comment="A comment",
            ),
            PdbTrack(
                id=22,
                title="Second",
                file_path="/Contents/Artist/second.mp3",
                analyze_path="/PIONEER/USBANLZ/SHARED/ANLZ0001.DAT",
                artist_id=2,
                album_id=2,
                key_id=2,
                color_id=2,
                tempo_x100=12400,
                duration_s=98,
                rating=2,
            ),
            PdbTrack(
                id=33,
                title="Third",
                file_path="/Contents/Artist/third.mp3",
                artist_id=1,
                tempo_x100=12000,
                duration_s=77,
            ),
        ),
        artists={1: "Artist One", 2: "Artist Two"},
        albums={1: "Album One", 2: "Album Two"},
        genres={1: "House"},
        keys={1: "Am", 2: "8A"},
        colors={1: "red", 2: "Blue"},
        playlists=(
            PdbPlaylist(id=100, name="Root", is_folder=True, sort_order=0),
            PdbPlaylist(id=200, name="Folder", parent_id=100, is_folder=True, sort_order=0),
            PdbPlaylist(id=201, name="Later", parent_id=200, sort_order=2),
            PdbPlaylist(id=202, name="Earlier", parent_id=200, sort_order=1),
            PdbPlaylist(id=300, name="Empty", parent_id=100, sort_order=1, is_folder=True),
        ),
        playlist_entries=(
            (202, 22, 2),
            (201, 33, 1),
            (202, 11, 0),
            (201, 22, 0),
        ),
    )


def _write_stick(root: Path) -> None:
    write_export_pdb(root, _export())
    (root / "Contents/Artist").mkdir(parents=True)
    for name in ("first.mp3", "second.mp3", "third.mp3"):
        (root / "Contents/Artist" / name).write_bytes(b"synthetic audio")

    first = root / "PIONEER/USBANLZ/SHARED/ANLZ0000.DAT"
    write_track(
        root,
        str(first.relative_to(root)),
        dat=pmai(pqtz([(1, 128.5, 100), (2, 128.5, 568)])),
        ext=pmai(
            pco2(1, pcp2(1, 100, comment="Drop", color=6, loop_ms=500)),
            pco2(0, pcp2(0, 900, comment="Memory", color=2), pcp2(0, 1200, loop_ms=1500)),
        ),
    )
    second = root / "PIONEER/USBANLZ/SHARED/ANLZ0001.DAT"
    write_track(
        root,
        str(second.relative_to(root)),
        dat=pmai(pqtz([(1, 124.0, 250)])),
        ext=pmai(pco2(1, pcp2(3, 250, comment="Cue", color=5)), pco2(0)),
    )


def test_reads_metadata_analysis_and_nested_playlist_order(tmp_path: Path) -> None:
    """[if] a synthetic export has ANLZ pairs [then] metadata, cues, beats and nesting survive, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    before = sorted((path.relative_to(root), path.read_bytes()) for path in root.rglob("*") if path.is_file())

    read = read_rekordbox_usb(root)
    first, second, third = read.library.tracks
    assert first.track_id == "rekordbox-usb:11"
    assert first.artists == ("Artist One",)
    assert first.album == "Album One"
    assert first.bpm == 128.5
    assert first.key_camelot == "8A"
    assert first.rating == 4
    assert first.duration_ms == 123000
    assert first.play_count == 6
    assert first.color_rgb == 0xFF0000
    assert first.file_path == str((root / "Contents/Artist/first.mp3").resolve())
    assert first.extensions["x_genre"] == "House"
    assert first.extensions["x_comment"] == "A comment"
    assert [(beat.position_ms, beat.bpm, beat.terminal) for beat in first.beats] == [
        (100, 128.5, False),
        (568, 128.5, True),
    ]
    assert [(cue.type, cue.index, cue.position_ms, cue.name, cue.color_rgb, cue.length_ms) for cue in first.cues] == [
        ("hot", 0, 100, "Drop", 0x0000FF, 400),
        ("memory", 0, 900, "Memory", 0xFF8C00, None),
        ("loop", 0, 1200, "", None, 300),
    ]
    assert second.key_camelot == "8A"
    assert second.cues[0].index == 2
    assert third.beats == ()
    assert third.cues == ()
    assert read.notes["analysis missing"] == 1

    root_playlist = read.library.playlists[0]
    folder = root_playlist.children[0]
    assert root_playlist.name == "Root"
    assert [child.name for child in root_playlist.children] == ["Folder", "Empty"]
    assert [child.name for child in folder.children] == ["Earlier", "Later"]
    assert root_playlist.children[1].children == ()
    assert folder.children[0].track_ids == ("rekordbox-usb:11", "rekordbox-usb:22")
    assert folder.children[1].track_ids == ("rekordbox-usb:22", "rekordbox-usb:33")
    wire = library_to_wire_document(read.library, source="rekordbox")
    assert wire["tracks"][0]["track_id"] == "rekordbox-usb:11"
    assert wire["tracks"][0]["bpm"]["modified_at"] == utc_mtime(root / "PIONEER/rekordbox/export.pdb").replace(
        microsecond=0
    ).isoformat().replace("+00:00", "Z")
    validation_errors = validate_document(wire)
    assert validation_errors
    assert all(
        "track_id" in error or "content_hash" in error or "tracks_ordered" in error for error in validation_errors
    )
    after = sorted((path.relative_to(root), path.read_bytes()) for path in root.rglob("*") if path.is_file())
    assert after == before

    repeated = read_rekordbox_usb(root)
    assert repeated == read


def _rewrite_with_third_analysis(root: Path, analyze_path: str) -> None:
    export = _export()
    tracks = (*export.tracks[:2], replace(export.tracks[2], analyze_path=analyze_path))
    write_export_pdb(root, replace(export, tracks=tracks))


@pytest.mark.parametrize(
    ("analyze_path", "analysis_file", "note"),
    [
        (
            "/PIONEER/USBANLZ/SHARED/MISSING.DAT",
            None,
            "analysis missing",
        ),
        (
            "/PIONEER/USBANLZ/SHARED/BAD.DAT",
            b"not anlz",
            "analysis dropped: unreadable",
        ),
        (
            "/PIONEER/Elsewhere/ANLZ0000.DAT",
            None,
            "analysis dropped: path refused",
        ),
    ],
)
def test_analysis_failures_are_counted_without_dropping_tracks(
    tmp_path: Path,
    analyze_path: str,
    analysis_file: bytes | None,
    note: str,
) -> None:
    """[if] one ANLZ path fails [then] its track remains with empty analysis, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    _rewrite_with_third_analysis(root, analyze_path)
    if analysis_file is not None:
        path = root / analyze_path.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(analysis_file)

    read = read_rekordbox_usb(root)

    assert read.library.tracks[2].beats == ()
    assert read.library.tracks[2].cues == ()
    assert read.notes[note] == 1


def test_pco_b_cues_and_empty_grid_are_preserved(tmp_path: Path) -> None:
    """[if] only legacy cues or no PQTZ are present [then] lanes remain honest, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    first = root / "PIONEER/USBANLZ/SHARED/ANLZ0000.DAT"
    write_track(root, str(first.relative_to(root)), dat=pmai(pcob(1, pcpt(2, 100, 500))))
    first.with_suffix(".EXT").unlink()

    read = read_rekordbox_usb(root)

    assert [(cue.type, cue.index, cue.position_ms, cue.length_ms) for cue in read.library.tracks[0].cues] == [
        ("hot", 1, 100, 400),
    ]
    assert read.library.tracks[0].beats == ()
    assert read.library.tracks[0].bpm == 128.5


def test_unsupported_colors_and_keys_are_counted_and_retained(tmp_path: Path) -> None:
    """[if] lookup values are unsupported [then] raw values are retained, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    export = _export()
    first = replace(export.tracks[0], color_id=9, key_id=9)
    write_export_pdb(
        root,
        replace(export, tracks=(first, *export.tracks[1:]), keys={9: "mystery"}),
    )

    read = read_rekordbox_usb(root)
    track = read.library.tracks[0]

    assert track.color_rgb is None
    assert track.extensions["x_rekordbox_usb_color"] == {"id": 9, "name": ""}
    assert track.key_camelot is None
    assert read.notes["color dropped: name not recognised"] == 1
    assert read.notes["key dropped: notation not recognised"] == 1


def test_unsupported_cue_color_is_an_extension(tmp_path: Path) -> None:
    """[if] a cue palette index is unsupported [then] the cue survives with a counted extension, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    first = root / "PIONEER/USBANLZ/SHARED/ANLZ0000.DAT"
    write_track(
        root,
        str(first.relative_to(root)),
        dat=pmai(pqtz([(1, 128.5, 100)])),
        ext=pmai(pco2(1, pcp2(1, 100, color=43))),
    )

    read = read_rekordbox_usb(root)
    track = read.library.tracks[0]

    assert track.cues[0].color_rgb is None
    assert track.extensions["x_rekordbox_usb_cue_colors"] == {"hot_cue:A:100": 43}
    assert read.notes["cue color dropped: palette index unsupported"] == 1


def test_location_containment_rejects_malformed_path_and_contents_symlink(tmp_path: Path) -> None:
    """[if] a PDB path resolves outside the stick [then] the read refuses it, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    export = _export()
    write_export_pdb(
        root, replace(export, tracks=(replace(export.tracks[0], file_path="/../outside.mp3"), *export.tracks[1:]))
    )
    with pytest.raises(ValueError, match="outside Contents"):
        read_rekordbox_usb(root)

    shutil.rmtree(root / "Contents")
    _write_stick(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.rmtree(root / "Contents")
    try:
        (root / "Contents").symlink_to(outside, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"symlink capability unavailable: {exc}")
    with pytest.raises(ValueError, match="Contents directory escapes volume"):
        read_rekordbox_usb(root)


def test_directory_location_is_counted_without_dropping_track(tmp_path: Path) -> None:
    """[if] an audio path is a directory [then] the track remains with a location note, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    audio = root / "Contents/Artist/third.mp3"
    audio.unlink()
    audio.mkdir()

    read = read_rekordbox_usb(root)

    assert read.library.tracks[2].file_path == str(audio.resolve())
    assert read.notes["location dropped: path is not a file"] == 1


def test_unknown_membership_and_leaf_parent_are_not_silent(tmp_path: Path) -> None:
    """[if] playlist references are malformed [then] unknown rows count and leaf children refuse, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    export = _export()
    write_export_pdb(root, replace(export, playlist_entries=(*export.playlist_entries, (202, 999, 3))))
    read = read_rekordbox_usb(root)
    assert read.notes["playlist entry dropped: unknown track"] == 1

    malformed = replace(
        export,
        playlists=(PdbPlaylist(id=1, name="Leaf"), PdbPlaylist(id=2, name="Child", parent_id=1)),
        playlist_entries=(),
    )
    write_export_pdb(root, malformed)
    with pytest.raises(ValueError, match="not a folder but has children"):
        read_rekordbox_usb(root)


def test_missing_export_is_reported(tmp_path: Path) -> None:
    """[if] export.pdb is absent [then] the reader raises FileNotFoundError, [else stop]."""
    with pytest.raises(FileNotFoundError, match=r"export\.pdb"):
        read_rekordbox_usb(tmp_path / "stick")


def test_missing_audio_keeps_track_and_membership(tmp_path: Path) -> None:
    """[if] an exported audio file is absent [then] its row and membership remain, [else stop]."""
    root = tmp_path / "stick"
    _write_stick(root)
    (root / "Contents/Artist/third.mp3").unlink()

    read = read_rekordbox_usb(root)

    assert len(read.library.tracks) == 3
    third = read.library.tracks[2]
    assert third.file_path == str((root / "Contents/Artist/third.mp3").resolve())
    assert read.notes == {
        "analysis missing": 1,
        "location dropped: file missing on stick": 1,
    }
    folder = read.library.playlists[0].children[0]
    assert folder.children[1].track_ids == ("rekordbox-usb:22", "rekordbox-usb:33")
