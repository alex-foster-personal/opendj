"""[if] a file root is ingested [then] only that file reaches real state, [else stop]."""

import wave
from pathlib import Path

import pytest

from apps.shared.scan_mass_missing import MassMissingError
from apps.shared.state import db
from apps.shared.state.ingest import folder
from apps.shared.state.writer import StateWriter

pytestmark = pytest.mark.requirement("LIBM-16634")


def write_audio(path: Path) -> Path:
    """Synthesized PCM WAV input; the ingest and playable probe run unchanged."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(b"\x10\x00" * 4410)
    return path


def test_file_root_never_calls_directory_scanner(tmp_path, monkeypatch):
    path = write_audio(tmp_path / "music" / ".picked.WAV")
    write_audio(path.parent / "sibling.wav")
    write_audio(path.parent / "nested" / "peer.wav")

    def no_walk(_roots):
        pytest.fail("a file root must not call the directory scanner")

    monkeypatch.setattr(folder.audio_files, "scan_music_files", no_walk)
    monkeypatch.setattr(folder.fs_access, "probe_all", lambda roots, **kw: [] if not roots else no_walk(roots))
    conn = db.open_rw(tmp_path / "state.db")
    try:
        with StateWriter(conn, actor="test") as writer:
            first = folder.ingest_folder(writer, [path], dry_run=False)
            assert first.tracks_inserted == 1
            before = conn.execute("SELECT stable_id, file_path FROM tracks").fetchall()
            assert len(before) == 1 and before[0][1] == str(path)
            again = folder.ingest_folder(writer, [path], dry_run=False)
            assert again.tracks_inserted == 0
            assert conn.execute("SELECT stable_id, file_path FROM tracks").fetchall() == before
    finally:
        conn.close()


@pytest.mark.parametrize("dry_run,corrupt", [(True, False), (False, True)])
def test_no_track_written_on_dry_run_or_corrupt_file(tmp_path, dry_run, corrupt):
    path = write_audio(tmp_path / "picked.wav")
    if corrupt:
        path.write_bytes(b"not audio")
    conn = db.open_rw(tmp_path / "state.db")
    try:
        with StateWriter(conn, actor="test") as writer:
            report = folder.ingest_folder(writer, [path], dry_run=dry_run)
        assert conn.execute("SELECT count(*) FROM tracks").fetchone()[0] == 0
        if corrupt:
            assert report.files_rejected_unplayable == 1
        else:
            assert conn.execute("SELECT count(*) FROM events").fetchone()[0] == 0
    finally:
        conn.close()


def test_mixed_roots_keep_order_and_directory_hidden_filter(tmp_path):
    selected = write_audio(tmp_path / "picked" / ".selected.WAV")
    root = tmp_path / "library"
    visible = write_audio(root / "visible.wav")
    write_audio(root / ".hidden.wav")
    write_audio(root / ".cache" / "hidden.wav")
    entries, denied, dataless = folder.collect_audio([selected, root, selected])
    assert [entry.path for entry in entries] == [selected, visible]
    assert denied == [] and dataless == 0


def test_guard_counts_files_instead_of_identities_and_still_refuses_missing(tmp_path):
    path = write_audio(tmp_path / "picked.wav")
    conn = db.open_rw(tmp_path / "state.db")
    try:
        with StateWriter(conn, actor="test") as writer:
            for sid in ("one", "two", "three"):
                writer.upsert_track(
                    stable_id=sid,
                    stable_id_tier="inferred",
                    title=sid,
                    artists=[],
                    album=None,
                    isrc=None,
                    duration_ms=100,
                    file_path=str(path),
                )
            report = folder.ingest_folder(writer, [path], dry_run=False)
            assert report.files_seen == 1
            assert report.tracks_inserted == 0
            assert conn.execute("SELECT count(*) FROM tracks").fetchone()[0] == 3
            path.unlink()
            with pytest.raises(MassMissingError) as caught:
                folder.ingest_folder(writer, [path.parent], dry_run=False)
            assert caught.value.prior_n == 1
            assert caught.value.current_n == 0
    finally:
        conn.close()
