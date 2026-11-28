"""Re-import when hydrated library files or rekordbox rows drift.

Split from tests/scripts/test_fixture_pack.py for the 600-line gate (#10938).
"""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import sqlite3
import struct
import subprocess
import sys
import wave
import zipfile
from pathlib import Path

import pytest

from tests.scripts.fixture_pack_helpers import (
    FIXTURE,
    PACK,
    ROOT,
    _adopted,
    _analyzed_zip,
    _cached_zip,
    _env,
    _export,
    _interrupted,
    _library,
    _location_row,
    _old_library,
    _rekordbox_mapped,
    _rewritten,
    _run,
    _tree,
    _with_master_db,
    _AS_WINDOWS,
    _REWRITE,
    _SERVE_CHECK,
)
from tests.sync.usb.anlz_bytes import grid, pmai, pqtz


def test_a_master_db_flag_that_disagrees_with_the_bundle_is_refused(tmp_path: Path) -> None:
    zpath, _ = _analyzed_zip(tmp_path)
    denied = _rewritten(zpath, tmp_path / "denied.zip", lambda m: m | {"has_master_plain_db": False})
    check = [sys.executable, str(FIXTURE), "check", "--zip"]
    got = subprocess.run([*check, str(denied)], capture_output=True, text=True, check=False)
    assert got.returncode == 2 and "has_master_plain_db does not match" in got.stderr, got.stderr
    assert _run(tmp_path, "adopt", "--zip", str(denied), "--tag", "fixture-pack-20261013-000124").returncode == 2
    # Control: the export's own flag matches its bundle.
    assert subprocess.run([*check, str(zpath)], check=False).returncode == 0


def test_direct_import_refuses_a_dir_holding_paths_it_would_overwrite(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    imp = [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir"]
    target = tmp_path / "mine"
    keep = target / "audio" / "set.wav"
    keep.parent.mkdir(parents=True)
    keep.write_text("not a fixture")
    got = subprocess.run([*imp, str(target)], capture_output=True, text=True, check=False)
    assert got.returncode == 2 and "already holds ['audio']" in got.stderr, got.stderr
    assert keep.read_text() == "not a fixture"
    # Controls: unrelated files do not block an import, and --force is consent to replace.
    other = tmp_path / "other"
    other.mkdir()
    (other / "notes.txt").write_text("kept")
    assert subprocess.run([*imp, str(other)], check=False).returncode == 0
    assert (other / "notes.txt").read_text() == "kept"
    assert subprocess.run([*imp, str(target), "--force"], check=False).returncode == 0


def test_members_outside_the_library_roots_are_refused(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, {"notes.txt": b"replace me"})
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(bad)], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and "outside" in got.stderr, got.stderr
    target = tmp_path / "t"
    target.mkdir()
    (target / "notes.txt").write_text("mine")
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(bad), "--data-dir", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 2 and (target / "notes.txt").read_text() == "mine", got.stderr
    # Control: an extra file under a library root passes.
    ok = _rewritten(zpath, tmp_path / "ok.zip", lambda m: m, {"state/notes.txt": b"x"})
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(ok)], check=False).returncode == 0


def test_a_member_path_past_the_macos_limit_is_refused_before_anything_is_removed(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    name = "audio/" + "/".join(["c" * 200] * 2) + "/z.bin"  # within the member cap
    bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, {name: b"z"})
    long_dir = tmp_path.joinpath(*["e" * 200] * 3)  # with the name, past 1024 bytes
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert (
        subprocess.run([*imp, str(zpath), "--data-dir", str(long_dir)], check=False).returncode == 2
    )  # sqlite refuses it too
    got = subprocess.run([*imp, str(bad), "--data-dir", str(long_dir)], capture_output=True, text=True, check=False)
    assert got.returncode == 2 and "1024-byte path limit" in got.stderr, got.stderr
    # Control: the same bundle imports under a short data dir.
    assert subprocess.run([*imp, str(bad), "--data-dir", str(tmp_path / "short")], check=False).returncode == 0


@pytest.mark.parametrize("root", ["state", "audio", "pioneer-share", "master.plain.db"])
def test_forced_import_replaces_a_library_root_that_is_a_file_or_a_directory(tmp_path: Path, root: str) -> None:
    zpath, _ = _export(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    shape = out / root
    if root == "master.plain.db":
        shape.mkdir()  # a directory where a file belongs
    else:
        shape.write_text("a file where a directory belongs")
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out), "--force"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    assert (out / "state" / "state.db").is_file()


def test_ensure_force_keeps_the_library_when_the_importer_refuses_the_target(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000125")
    long_dir = tmp_path.joinpath(*["d" * 200] * 3)  # fine for ensure, too long for SQLite
    keep = long_dir / "audio" / "keep.wav"
    keep.parent.mkdir(parents=True)
    keep.write_text("x")
    (long_dir / "state").mkdir()
    (long_dir / "state" / "state.db").write_text("earlier")

    got = _run(tmp_path, "ensure", "--data-dir", str(long_dir), "--force")
    assert got.returncode == 2, got.stderr
    assert "SQLite cannot open" in got.stderr and "put back" in got.stderr, got.stderr
    assert keep.read_text() == "x"
    assert (long_dir / "state" / "state.db").read_text() == "earlier"
    assert [p.name for p in long_dir.iterdir() if p.name.startswith(".fixture-pack.old-")] == []
    # The library is the user's again: one forced attempt does not make the dir the script's.
    assert not (long_dir / ".fixture-pack.importing").exists()
    again = _run(tmp_path, "ensure", "--data-dir", str(long_dir))
    assert again.returncode == 2 and "refusing to overwrite" in again.stderr, again.stderr
    # Control: the same forced ensure into a short dir replaces its library and leaves no copy aside.
    short = tmp_path / "short"
    (short / "audio").mkdir(parents=True)
    (short / "audio" / "keep.wav").write_text("x")
    ok = _run(tmp_path, "ensure", "--data-dir", str(short), "--force")
    assert ok.returncode == 0, ok.stderr
    assert not (short / "audio" / "keep.wav").exists()
    assert [p.name for p in short.iterdir() if p.name.startswith(".fixture-pack.old-")] == []


def test_import_leaves_an_unrelated_file_named_like_the_probe(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    theirs = out / ".fixture-probe-state.db"
    theirs.write_text("not ours")
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    assert theirs.read_text() == "not ours"
    assert [p.name for p in out.iterdir() if p.name.startswith(".fixture-probe-")] == [theirs.name]


@pytest.mark.parametrize("damage", ["empty", "truncated"])
def test_a_damaged_state_db_means_import_again(tmp_path: Path, damage: str) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000126")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    db = out / "state" / "state.db"
    # The engine writes to state.db after import, so the last pages are its rows
    # and cutting them leaves the schema pages whole.
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE engine_rows (b BLOB)")
    con.executemany("INSERT INTO engine_rows VALUES (?)", [(os.urandom(3000),) for _ in range(20)])
    con.commit()
    con.close()
    good = db.read_bytes()
    # Control: a library the engine wrote to still takes the fast path.
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    db.write_bytes(b"" if damage == "empty" else good[: len(good) - 4096])

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "state/state.db" in got.stderr, got.stderr
    con = sqlite3.connect(db)
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con.close()


def test_a_library_an_interrupted_run_moved_aside_survives_a_failed_retry(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000127")
    long_dir = tmp_path.joinpath(*["d" * 200] * 3)  # the retry's import fails here too
    long_dir.mkdir(parents=True)
    _interrupted(long_dir)

    got = _run(tmp_path, "ensure", "--data-dir", str(long_dir))
    assert got.returncode == 2, got.stderr
    assert (long_dir / "audio" / "keep.wav").read_text() == "x"
    assert not (long_dir / "audio" / "partial.wav").exists()
    assert [p.name for p in long_dir.iterdir() if p.name.startswith(".fixture-pack.old-")] == []
    # Control: a retry that succeeds replaces it with the pack and leaves no copy aside.
    short = tmp_path / "short"
    short.mkdir()
    _interrupted(short)
    ok = _run(tmp_path, "ensure", "--data-dir", str(short))
    assert ok.returncode == 0, ok.stderr
    assert not (short / "audio" / "keep.wav").exists() and (short / ".fixture-pack.json").is_file()
    assert [p.name for p in short.iterdir() if p.name.startswith(".fixture-pack.old-")] == []


@pytest.mark.parametrize("damage", ["unrelated", "track_row_gone", "track_renamed", "track_tombstoned"])
def test_a_state_db_that_no_longer_holds_the_pack_means_import_again(tmp_path: Path, damage: str) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000128")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    db = out / "state" / "state.db"
    if damage == "unrelated":
        db.unlink()
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE unrelated (x)")
    else:
        con = sqlite3.connect(db)
        con.execute("PRAGMA foreign_keys = OFF")
        # Gone, or still a row but no longer the pack's track.
        con.execute(
            {
                "track_row_gone": "DELETE FROM tracks",
                "track_renamed": "UPDATE tracks SET stable_id = 'someone-else'",
                "track_tombstoned": "UPDATE tracks SET deleted_at = '2026-10-13T15:00:00Z'",
            }[damage]
        )
    con.commit()
    con.close()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "state/state.db" in got.stderr, got.stderr
    con = sqlite3.connect(db)
    assert con.execute("SELECT count(*) FROM tracks").fetchone() == (1,)
    con.close()


def test_a_lost_rekordbox_row_means_import_again(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000129").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    master = out / "master.plain.db"
    # Control: another rekordbox row added later leaves the warm path alone.
    con = sqlite3.connect(master)
    con.execute("INSERT INTO djmdContent VALUES ('88', '/elsewhere.wav', '', '', 1, '', NULL, 0)")
    con.commit()
    con.close()
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    con = sqlite3.connect(master)
    con.execute("DELETE FROM djmdContent WHERE ID = '77'")  # the pack track's own row; '88' remains
    con.commit()
    con.close()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "master.plain.db" in got.stderr, got.stderr
    con = sqlite3.connect(master)
    assert con.execute("SELECT count(*) FROM djmdContent WHERE ID = '77'").fetchone() == (1,)
    con.close()


def test_putting_a_library_back_clears_a_root_the_import_created(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000130")
    long_dir = tmp_path.joinpath(*["d" * 200] * 3)  # the retry's import fails here
    aside = long_dir / ".fixture-pack.old-424242"
    (aside / "state").mkdir(parents=True)
    (aside / "state" / "state.db").write_text("earlier")
    (aside / ".moved").touch()  # every root was aside, so the import had begun
    (aside / ".owned").touch()
    (long_dir / "audio").mkdir()  # created by the killed import; the earlier library had no audio/
    (long_dir / "audio" / "partial.wav").write_text("half")
    (long_dir / ".fixture-pack.importing").write_text("fixture-pack-20261013-000130")

    got = _run(tmp_path, "ensure", "--data-dir", str(long_dir))
    assert got.returncode == 2, got.stderr
    assert (long_dir / "state" / "state.db").read_text() == "earlier"
    assert not (long_dir / "audio").exists()


def test_a_run_killed_mid_move_keeps_the_roots_it_had_not_moved(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000131")
    long_dir = tmp_path.joinpath(*["d" * 200] * 3)  # the retry's import fails here
    aside = long_dir / ".fixture-pack.old-424242"
    (aside / "state").mkdir(parents=True)  # moved before the kill
    (aside / "state" / "state.db").write_text("earlier")
    (aside / ".owned").touch()
    (long_dir / "audio").mkdir()  # not yet moved: still the earlier library's own
    (long_dir / "audio" / "keep.wav").write_text("x")
    (long_dir / "master.plain.db").write_text("earlier master")
    (long_dir / ".fixture-pack.importing").write_text("fixture-pack-20261013-000131")

    got = _run(tmp_path, "ensure", "--data-dir", str(long_dir))
    assert got.returncode == 2, got.stderr
    assert (long_dir / "state" / "state.db").read_text() == "earlier"
    assert (long_dir / "audio" / "keep.wav").read_text() == "x"
    assert (long_dir / "master.plain.db").read_text() == "earlier master"
    assert [p.name for p in long_dir.iterdir() if p.name.startswith(".fixture-pack.old-")] == []


def test_an_anlz_file_whose_mtime_moved_means_import_again(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000132").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    with zipfile.ZipFile(zpath) as z:
        anlz = json.loads(z.read("manifest.json"))["anlz_files"]
    arc, mtime = next(iter(anlz.items()))
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))  # control: untouched, the warm path holds
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    os.utime(out / arc)  # same bytes, a new mtime, as a copy that drops timestamps leaves it

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr, got.stderr
    assert (out / arc).stat().st_mtime == mtime


def test_a_moved_data_dir_means_import_again(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000133")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    moved = tmp_path / "moved"
    shutil.copytree(out, moved)  # marker and all
    shutil.rmtree(out)

    got = _run(tmp_path, "ensure", "--data-dir", str(moved))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "state/state.db" in got.stderr, got.stderr
    con = sqlite3.connect(moved / "state" / "state.db")
    (path,) = con.execute("SELECT file_path FROM tracks").fetchone()
    con.close()
    assert Path(path).is_relative_to(moved.resolve()) and Path(path).is_file()


@pytest.mark.parametrize("relabeled", [False, True])
@pytest.mark.parametrize("damage", ["deleted", "tombstoned"])
def test_an_analyzed_track_that_lost_its_rekordbox_link_means_import_again(
    tmp_path: Path, damage: str, relabeled: bool
) -> None:
    zpath, sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000134").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))  # control: the link is there, the warm path holds
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    if relabeled:  # this session's pack.json now calls the track unanalyzed, which skips its rekordbox checks
        m = tmp_path / "cache" / "fixture-pack-20261013-000134" / "pack.json"
        m.write_text(json.dumps({**json.loads(m.read_text()), "unanalyzed": [sid]}))
    con = sqlite3.connect(out / "state" / "state.db")
    con.execute(
        "DELETE FROM track_vendor_ids WHERE stable_id = ?"
        if damage == "deleted"
        else "UPDATE track_vendor_ids SET deleted_at = '2026-10-13T15:00:00Z' WHERE stable_id = ?",
        (sid,),
    )
    con.commit()
    con.close()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == (4 if relabeled else 0), got.stderr
    if relabeled:
        # A different pack identity from the marker's, so no warm check trusts the
        # list; and the bundled databases say the track is analyzed, so the import
        # refuses the edited pack.json rather than record the list in a new marker.
        assert got.returncode == 4 and "unanalyzed tracks than its zip" in got.stderr, got.stderr
        assert not (tmp_path / "cache" / "fixture-pack-20261013-000134" / "pack.json").exists()
        got = _run(tmp_path, "ensure", "--data-dir", str(out))  # refetched from the project copy
        assert got.returncode == 0 and "tracks unpacked" in got.stderr, got.stderr
        assert json.loads((out / ".fixture-pack.json").read_text())["unanalyzed"] == []
    else:
        assert "importing it again" in got.stderr and "state/state.db" in got.stderr, got.stderr
    con = sqlite3.connect(out / "state" / "state.db")
    assert con.execute(
        "SELECT count(*) FROM track_vendor_ids WHERE stable_id = ? AND deleted_at IS NULL", (sid,)
    ).fetchone() == (1,)
    con.close()


def test_an_interrupted_forced_run_leaves_the_users_library_unowned(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000135")
    data = tmp_path / "data"
    data.mkdir()
    _interrupted(data, owned=False)

    got = _run(tmp_path, "ensure", "--data-dir", str(data))
    assert got.returncode == 2 and "refusing to overwrite" in got.stderr, got.stderr
    assert (data / "audio" / "keep.wav").read_text() == "x"
    assert not (data / ".fixture-pack.importing").exists()
    # Control: the same leftovers from a pack-written library are the script's to replace.
    owned = tmp_path / "owned"
    owned.mkdir()
    _interrupted(owned)
    ok = _run(tmp_path, "ensure", "--data-dir", str(owned))
    assert ok.returncode == 0, ok.stderr


def test_a_rekordbox_row_marked_deleted_means_import_again(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000136").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    con = sqlite3.connect(out / "master.plain.db")
    con.execute("UPDATE djmdContent SET rb_local_deleted = 1 WHERE ID = '77'")
    con.commit()
    con.close()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "master.plain.db" in got.stderr, got.stderr
    con = sqlite3.connect(out / "master.plain.db")
    assert con.execute("SELECT rb_local_deleted FROM djmdContent WHERE ID = '77'").fetchone() == (0,)
    con.close()


def test_a_failed_reimport_of_a_pack_library_keeps_the_dir_the_scripts(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000137")
    long_dir = tmp_path.joinpath(*["d" * 200] * 3)  # the import fails here
    (long_dir / "state").mkdir(parents=True)
    (long_dir / "state" / "state.db").write_text("an earlier pack's")
    (long_dir / ".fixture-pack.json").write_text("{}")  # an earlier pack's completion marker

    got = _run(tmp_path, "ensure", "--data-dir", str(long_dir))
    assert got.returncode == 2 and "put back" in got.stderr, got.stderr
    assert (long_dir / "state" / "state.db").read_text() == "an earlier pack's"
    assert (long_dir / ".fixture-pack.importing").exists()


def test_an_unanalyzed_track_linked_to_a_missing_rekordbox_row_stays_warm(tmp_path: Path) -> None:
    data, sid = _library(tmp_path)
    con = sqlite3.connect(data / "master.plain.db")  # the content table, without the track's row
    con.execute(
        "CREATE TABLE djmdContent (ID TEXT, FolderPath TEXT, ImagePath TEXT, AnalysisDataPath TEXT, Length INTEGER, "
        "Commnt TEXT, GenreID TEXT, rb_local_deleted INTEGER)"
    )
    con.commit()
    con.close()
    con = sqlite3.connect(data / "state" / "state.db")
    con.execute("INSERT INTO track_vendor_ids (stable_id, vendor, vendor_id) VALUES (?, 'rekordbox', '99')", (sid,))
    con.commit()
    con.close()
    zpath = tmp_path / "x.zip"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE),
            "export",
            "--data-dir",
            str(data),
            "--ids",
            sid,
            "--out",
            str(zpath),
            "--allow-unanalyzed",
        ],
        check=True,
    )
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000138", "--allow-unanalyzed"
        ).returncode
        == 0
    )
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0

    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr


def test_a_rekordbox_row_whose_folder_path_moved_means_import_again(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000139").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    master = out / "master.plain.db"
    con = sqlite3.connect(master)
    imported = con.execute("SELECT FolderPath FROM djmdContent WHERE ID = '77'").fetchone()[0]
    # Control: a row no analyzed pack track links to may change freely.
    con.execute("INSERT INTO djmdContent VALUES ('88', '/elsewhere.wav', '', '', 1, '', NULL, 0)")
    con.commit()
    con.close()
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    con = sqlite3.connect(master)
    con.execute("UPDATE djmdContent SET FolderPath = '/moved.wav' WHERE ID = '88'")
    con.commit()
    con.close()
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    con = sqlite3.connect(master)
    con.execute("UPDATE djmdContent SET FolderPath = '/Volumes/gone/a.wav' WHERE ID = '77'")
    con.commit()
    con.close()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "master.plain.db" in got.stderr, got.stderr
    con = sqlite3.connect(master)
    assert con.execute("SELECT FolderPath FROM djmdContent WHERE ID = '77'").fetchone() == (imported,)
    con.close()
    again = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert again.returncode == 0 and "importing it again" not in again.stderr, again.stderr


def test_ensure_refuses_a_dir_holding_paths_the_import_would_remove(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000122")
    target = tmp_path / "mine"
    keep = target / "audio" / "set.wav"
    keep.parent.mkdir(parents=True)
    keep.write_text("not a fixture")
    got = _run(tmp_path, "ensure", "--data-dir", str(target))
    assert got.returncode == 2 and "refusing to overwrite" in got.stderr, got.stderr
    assert keep.read_text() == "not a fixture"
    # Control: a dir holding only paths the import never touches is unpacked into.
    other = tmp_path / "other"
    notes = other / "notes.txt"
    notes.parent.mkdir()
    notes.write_text("kept")
    assert _run(tmp_path, "ensure", "--data-dir", str(other)).returncode == 0
    assert notes.read_text() == "kept" and (other / "state" / "state.db").is_file()


def test_a_project_zip_still_uploading_is_neither_used_nor_deleted(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000123"
    _adopted(tmp_path, tag)
    shared_zip = tmp_path / "shared" / tag / "odj-fixture.zip"
    whole = shared_zip.read_bytes()
    shared_zip.write_bytes(whole[: len(whole) // 2])  # as a mount shows an upload in flight
    got = _run(tmp_path, "ensure")
    assert got.returncode == 3, got.stderr  # no whole pack anywhere: nothing is unpacked from half a zip
    assert shared_zip.stat().st_size == len(whole) // 2  # and the other session's upload is left alone
    # A session whose own cache is damaged does not delete the in-flight project copy either.
    shared_zip.write_bytes(whole)
    assert _run(tmp_path, "ensure").returncode == 0
    cached = tmp_path / "cache" / tag / "odj-fixture.zip"
    raw = bytearray(cached.read_bytes())
    raw[len(raw) // 2] ^= 0xFF
    cached.write_bytes(bytes(raw))
    next((tmp_path / "cache" / tag / "data" / "audio").iterdir()).write_bytes(
        b"x"
    )  # force a reimport, so the hash check
    shared_zip.write_bytes(whole[: len(whole) // 2])
    got = _run(tmp_path, "ensure")
    assert got.returncode == 4 and "sha256 mismatch" in got.stderr, got.stderr
    assert shared_zip.stat().st_size == len(whole) // 2
    # Control: once the upload lands, the project copy serves the next run.
    shared_zip.write_bytes(whole)
    assert _run(tmp_path, "ensure").returncode == 0
