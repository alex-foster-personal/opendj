"""[if] an import succeeds [then] tracks and ordered playlists persist, [else stop]."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.ids import stable_id
from apps.shared.state.writer import StateWriter
from apps.shared.state.writer_common import compute_playlist_id
from apps.sync.usb import stick_import_copy as copier
from apps.sync.usb.stick_import_copy import CopyReport
from apps.sync.usb.stick_import_library import StickImportCounts, write_stick_import
from apps.sync.usb.stick_import_plan import StickImportPlan, plan_stick_import
from apps.sync.usb.stick_model import StickLibrary, StickPlaylist, StickTrack

pytestmark = pytest.mark.requirement("USBPLAY-10")


@pytest.fixture
def library(tmp_path: Path) -> StickLibrary:
    """Synthesized metadata and distinct byte payloads for SQLite acceptance tests."""
    mount = tmp_path / "stick"
    tracks = []
    for number in range(1, 6):
        track = StickTrack(
            id=f"track-{number}",
            pdb_id=number,
            title=f"Track {number}",
            artist=f"Artist {number}",
            album="Album",
            genre=None,
            key=None,
            bpm=None,
            duration_s=float(number) + 0.25,
            rating=0,
            play_count=0,
            file_path=f"/Contents/{number}.mp3",
            analyze_path=None,
            artwork_id=0,
            artwork_path=None,
            date_added=None,
        )
        source = mount / track.file_path.lstrip("/")
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(bytes([number, 0, 255]) * (number + 1))
        tracks.append(track)
    playlist = StickPlaylist(
        id="pl-1",
        pdb_id=1,
        name="Selected",
        parent_id=None,
        is_folder=False,
        sort_order=0,
        track_ids=("track-3", "track-1", "track-2"),
    )
    frozen_tracks = tuple(tracks)
    return StickLibrary(
        "synthetic",
        frozen_tracks,
        {track.pdb_id: track for track in frozen_tracks},
        (playlist,),
        (),
        len(playlist.track_ids),
        0,
        0,
        0,
    )


@pytest.fixture
def writer_and_conn(tmp_path: Path):
    conn = state_db.open_rw(tmp_path / "state.db")
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-usb-import")
    try:
        yield writer, conn
    finally:
        writer.close()
        conn.close()


def _plan(library: StickLibrary, tmp_path: Path, *, reference: bool = False) -> StickImportPlan:
    return plan_stick_import(
        library,
        scope="playlists",
        ids=(library.playlists[0].id,),
        file_mode="reference" if reference else "copy",
        mount=tmp_path / "stick",
        music_root=tmp_path / "music",
        present=copier.same_file,
    )


def _copy(plan: StickImportPlan, tmp_path: Path) -> copier.CopyReport:
    return copier.copy_plan(plan, mount=tmp_path / "stick", on_progress=lambda _event: None)


def _playlist_rows(conn: sqlite3.Connection, playlist_id: str) -> list[tuple[int, str]]:
    return conn.execute(
        "SELECT position, stable_id FROM playlist_memberships "
        "WHERE playlist_id = ? AND deleted_at IS NULL ORDER BY position",
        (playlist_id,),
    ).fetchall()


def test_copy_import_persists_ordered_tracks_and_playlist(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    plan = _plan(library, tmp_path)
    report = _copy(plan, tmp_path)

    counts = write_stick_import(writer, plan, report, library)

    assert counts == StickImportCounts(3, 0, 1)
    rows = conn.execute(
        "SELECT stable_id, title, artists_json, album, duration_ms, file_path FROM tracks ORDER BY file_path"
    ).fetchall()
    assert len(rows) == 3
    expected = {str(item.destination): item.track for item in plan.items}
    assert {row[5] for row in rows} == set(expected)
    for row_stable_id, title, artists_json, album, duration_ms, file_path in rows:
        track = expected[file_path]
        assert title == track.title
        assert json.loads(artists_json) == [track.artist]
        assert album == track.album
        assert duration_ms == int(track.duration_s * 1000)
        assert row_stable_id
        assert Path(file_path).is_file()

    playlist_row = conn.execute(
        "SELECT vendor, vendor_pl_id FROM playlists WHERE playlist_id = ?",
        (compute_playlist_id("usb-import", library.playlists[0].id),),
    ).fetchone()
    assert playlist_row == ("usb-import", library.playlists[0].id)

    playlist_id = compute_playlist_id("usb-import", library.playlists[0].id)
    member_ids = [row[1] for row in _playlist_rows(conn, playlist_id)]
    titles = [conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (sid,)).fetchone()[0] for sid in member_ids]
    assert titles == [
        "Track 3",
        "Track 1",
        "Track 2",
    ]

    writer.close()
    conn.close()
    reopened = state_db.open_rw(tmp_path / "state.db")
    try:
        assert reopened.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3
        assert len(_playlist_rows(reopened, playlist_id)) == 3
    finally:
        reopened.close()


def test_repeat_import_updates_in_place_without_duplicates(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    first_plan = _plan(library, tmp_path)
    first_report = _copy(first_plan, tmp_path)
    first = write_stick_import(writer, first_plan, first_report, library)
    stable_ids = [row[0] for row in conn.execute("SELECT stable_id FROM tracks ORDER BY stable_id")]
    playlist_id = compute_playlist_id("usb-import", "pl-1")
    first_order = [row[1] for row in _playlist_rows(conn, playlist_id)]

    repeat = write_stick_import(writer, first_plan, first_report, library)

    assert first.tracks_added == 3
    assert repeat == StickImportCounts(0, 0, 1)
    assert [row[0] for row in conn.execute("SELECT stable_id FROM tracks ORDER BY stable_id")] == stable_ids
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM playlists").fetchone()[0] == 1
    assert [row[1] for row in _playlist_rows(conn, playlist_id)] == first_order

    skipped_plan = _plan(library, tmp_path)
    assert [item.action for item in skipped_plan.items] == ["skip_present"] * 3
    skipped_report = _copy(skipped_plan, tmp_path)
    assert skipped_report == CopyReport(0, 3, ())
    skipped = write_stick_import(writer, skipped_plan, skipped_report, library)
    assert skipped == StickImportCounts(0, 0, 1)
    assert [row[1] for row in _playlist_rows(conn, playlist_id)] == first_order


def test_reference_import_stores_stick_paths(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    plan = _plan(library, tmp_path, reference=True)
    report = _copy(plan, tmp_path)

    counts = write_stick_import(writer, plan, report, library)

    assert counts == StickImportCounts(3, 0, 1)
    paths = {row[0] for row in conn.execute("SELECT file_path FROM tracks")}
    assert paths == {str(item.source) for item in plan.items}
    playlist_id = compute_playlist_id("usb-import", library.playlists[0].id)
    member_ids = [row[1] for row in _playlist_rows(conn, playlist_id)]
    assert [
        conn.execute("SELECT file_path FROM tracks WHERE stable_id = ?", (stable_id,)).fetchone()[0]
        for stable_id in member_ids
    ] == [str(item.source) for item in plan.items]
    assert not (tmp_path / "music").exists()


def test_failed_copy_is_omitted_but_playlist_survivors_keep_order(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    plan = plan_stick_import(
        library,
        scope="playlists",
        ids=("pl-1",),
        mount=tmp_path / "stick",
        music_root=tmp_path / "music",
        present=lambda _source, _destination: False,
    )
    failed_source = plan.items[1].source
    failed_source.unlink()
    report = _copy(plan, tmp_path)
    assert len(report.failed) == 1

    counts = write_stick_import(writer, plan, report, library)

    assert counts.tracks_added == 2
    playlist_id = compute_playlist_id("usb-import", "pl-1")
    member_ids = [row[1] for row in _playlist_rows(conn, playlist_id)]
    titles = [conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (sid,)).fetchone()[0] for sid in member_ids]
    assert titles == ["Track 3", "Track 2"]


def test_changed_metadata_updates_existing_rows_and_replaces_membership_order(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    first_plan = _plan(library, tmp_path)
    write_stick_import(writer, first_plan, _copy(first_plan, tmp_path), library)
    before = {title: stable_id for stable_id, title in conn.execute("SELECT stable_id, title FROM tracks")}
    changed = replace(
        library,
        tracks=tuple(
            replace(track, title="Changed 3", duration_s=9.5) if track.id == "track-3" else track
            for track in library.tracks
        ),
        playlists=(replace(library.playlists[0], name="Renamed", track_ids=("track-2", "track-1", "track-3")),),
    )
    second_plan = _plan(changed, tmp_path)

    counts = write_stick_import(writer, second_plan, _copy(second_plan, tmp_path), changed)

    assert counts == StickImportCounts(0, 1, 1)
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3
    assert conn.execute("SELECT stable_id FROM tracks WHERE title = 'Changed 3'").fetchone()[0] == before["Track 3"]
    playlist_id = compute_playlist_id("usb-import", "pl-1")
    titles = [
        conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (sid,)).fetchone()[0]
        for _, sid in _playlist_rows(conn, playlist_id)
    ]
    assert titles == ["Track 2", "Track 1", "Changed 3"]
    assert conn.execute("SELECT name FROM playlists WHERE playlist_id = ?", (playlist_id,)).fetchone()[0] == "Renamed"


def test_destination_mtime_reuses_identity_and_stronger_identity_fields(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    plan = _plan(library, tmp_path)
    report = _copy(plan, tmp_path)
    stronger_isrc = "USRC17607839"
    stronger_id, stronger_tier = stable_id(isrc=stronger_isrc)
    destination = plan.items[0].destination
    writer.upsert_track(
        stable_id=stronger_id,
        stable_id_tier=stronger_tier,
        title="Old title",
        artists=[],
        album=None,
        isrc=stronger_isrc,
        duration_ms=100,
        file_path=str(destination),
        content_hash="content-hash",
        audio_hash="audio-hash",
    )

    first = write_stick_import(writer, plan, report, library)
    first_ids = {row[0] for row in conn.execute("SELECT stable_id FROM tracks")}
    destination.touch()
    second_plan = _plan(library, tmp_path)
    second_report = _copy(second_plan, tmp_path)
    second = write_stick_import(writer, second_plan, second_report, library)

    assert first.tracks_added == 2
    assert first.tracks_updated == 1
    assert second == StickImportCounts(0, 0, 1)
    assert {row[0] for row in conn.execute("SELECT stable_id FROM tracks")} == first_ids
    retained = conn.execute(
        "SELECT stable_id_tier, isrc, content_hash, audio_hash FROM tracks WHERE stable_id = ?",
        (stronger_id,),
    ).fetchone()
    assert retained == ("isrc", stronger_isrc, "content-hash", "audio-hash")


def test_overlapping_playlists_preserve_repeated_memberships(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    playlists = (
        replace(library.playlists[0], track_ids=("track-3", "track-1", "track-3")),
        StickPlaylist("pl-2", 2, "Second", None, False, 1, ("track-2", "track-1", "track-2")),
    )
    overlapping = replace(library, playlists=playlists)
    plan = plan_stick_import(
        overlapping,
        scope="playlists",
        ids=("pl-1", "pl-2"),
        mount=tmp_path / "stick",
        music_root=tmp_path / "music",
        present=copier.same_file,
    )

    counts = write_stick_import(writer, plan, _copy(plan, tmp_path), overlapping)

    assert counts == StickImportCounts(3, 0, 2)
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3
    for playlist in playlists:
        playlist_id = compute_playlist_id("usb-import", playlist.id)
        member_titles = [
            conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (sid,)).fetchone()[0]
            for _, sid in _playlist_rows(conn, playlist_id)
        ]
        assert member_titles == [
            next(track.title for track in overlapping.tracks if track.id == track_id) for track_id in playlist.track_ids
        ]


def test_empty_playlist_and_track_only_scope_write_their_planned_rows(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    empty_playlist = replace(library.playlists[0], track_ids=())
    empty_plan = StickImportPlan((), (empty_playlist,))
    empty_counts = write_stick_import(writer, empty_plan, CopyReport(0, 0, ()), library)
    empty_id = compute_playlist_id("usb-import", empty_playlist.id)
    assert empty_counts == StickImportCounts(0, 0, 1)
    assert _playlist_rows(conn, empty_id) == []

    track_plan = plan_stick_import(
        library,
        scope="tracks",
        ids=("track-1",),
        mount=tmp_path / "stick",
        music_root=tmp_path / "music",
        present=copier.same_file,
    )
    track_counts = write_stick_import(writer, track_plan, _copy(track_plan, tmp_path), library)
    assert track_counts == StickImportCounts(1, 0, 0)
    assert conn.execute("SELECT COUNT(*) FROM playlists").fetchone()[0] == 1


def test_stat_failure_rolls_back_the_import(
    library: StickLibrary,
    tmp_path: Path,
    writer_and_conn,
) -> None:
    writer, conn = writer_and_conn
    plan = _plan(library, tmp_path)
    report = _copy(plan, tmp_path)
    plan.items[1].destination.unlink()
    with pytest.raises(FileNotFoundError):
        write_stick_import(writer, plan, report, library)
    assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM playlists").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
