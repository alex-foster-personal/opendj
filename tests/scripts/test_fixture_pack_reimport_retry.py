"""Import-again retries, warm-path stamps, and location-row updates.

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


def test_a_completion_marker_without_the_rekordbox_record_means_import_once_more(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000140").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    done = out / ".fixture-pack.json"
    marker = json.loads(done.read_text())
    assert marker["master_folder_paths"] and marker["master_folder_paths"][0][0] == "77", marker
    del marker["master_folder_paths"]  # as an earlier version of the script wrote it
    done.write_text(json.dumps(marker))

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0 and "importing it again" in got.stderr, got.stderr
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr


def test_a_rekordbox_row_whose_analysis_path_moved_means_import_again(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000141").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    master = out / "master.plain.db"
    con = sqlite3.connect(master)
    imported = con.execute("SELECT AnalysisDataPath FROM djmdContent WHERE ID = '77'").fetchone()[0]
    assert imported, "the pack track's row carries its ANLZ path"
    con.execute("UPDATE djmdContent SET AnalysisDataPath = '' WHERE ID = '77'")
    con.commit()
    con.close()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "master.plain.db" in got.stderr, got.stderr
    con = sqlite3.connect(master)
    assert con.execute("SELECT AnalysisDataPath FROM djmdContent WHERE ID = '77'").fetchone() == (imported,)
    con.close()


def test_a_track_claiming_anlz_the_bundle_lacks_is_refused(tmp_path: Path) -> None:
    zpath, sid = _analyzed_zip(tmp_path)
    with zipfile.ZipFile(zpath) as z:
        claimed = json.loads(z.read("manifest.json"))["tracks"][sid]["anlz"]
    assert claimed, "the export marks the track analyzed"

    def unbundle(m: dict) -> dict:
        for n in claimed:
            del m["anlz_files"][n]
        return m

    bad = _rewritten(zpath, tmp_path / "bad.zip", unbundle, drop=tuple(claimed))
    check = [sys.executable, str(FIXTURE), "check", "--zip"]
    got = subprocess.run([*check, str(bad)], capture_output=True, text=True, check=False)
    assert got.returncode == 2 and "track anlz entries are not bundled" in got.stderr, got.stderr
    imp = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(bad), "--data-dir", str(tmp_path / "out")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert imp.returncode == 2 and not (tmp_path / "out" / "state").exists(), imp.stderr

    def unanalyzed(m: dict) -> dict:
        m = unbundle(m)
        m["tracks"][sid]["anlz"] = []
        return m

    # Control: the same bundle with the claim dropped is an unanalyzed track, which checks clean.
    ok = _rewritten(zpath, tmp_path / "ok.zip", unanalyzed, drop=tuple(claimed))
    assert subprocess.run([*check, str(ok)], check=False).returncode == 0


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="RLIMIT_AS, the memory cap this measures under, is enforced only on Linux",
)
def test_check_and_adopt_stream_a_database_bigger_than_their_memory(tmp_path: Path) -> None:
    import resource

    zpath, _sid = _export(tmp_path)
    db = tmp_path / "big.db"
    with zipfile.ZipFile(zpath) as z, z.open("state/state.db") as src, open(db, "wb") as dst:
        shutil.copyfileobj(src, dst)
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE pad (b BLOB)")
    con.execute("INSERT INTO pad VALUES (zeroblob(300 * 1024 * 1024))")
    con.commit()
    con.close()
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(zpath) as small, zipfile.ZipFile(big, "w") as padded:
        for item in small.infolist():
            if item.filename == "state/state.db":
                padded.write(db, "state/state.db")
            else:
                padded.writestr(item, small.read(item))
    db.unlink()
    cap = 150 << 20  # half the padded state.db: holding the member whole cannot fit

    def capped() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    env = {
        **os.environ,
        "ODJ_FIXTURE_SHARED": str(tmp_path / "shared"),
        "ODJ_FIXTURE_CACHE": str(tmp_path / "cache"),
        "ODJ_FIXTURE_REPO": "invalid/./repo",
        "GH_TOKEN": "",
    }
    check = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(big)],
        capture_output=True,
        text=True,
        check=False,
        preexec_fn=capped,
    )
    assert check.returncode == 0, check.stderr[-2000:]
    adopt = subprocess.run(
        [
            sys.executable,
            str(PACK),
            "adopt",
            "--zip",
            str(big),
            "--tag",
            "fixture-pack-20261013-000142",
            "--allow-unanalyzed",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
        preexec_fn=capped,
    )
    assert adopt.returncode == 0, adopt.stderr[-2000:]


def test_a_replaced_cached_zip_is_not_trusted_by_the_warm_path(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000143"
    zpath, sid = _export(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    cached = _cached_zip(tmp_path, tag)
    with zipfile.ZipFile(cached) as z:
        audio = json.loads(z.read("manifest.json"))["tracks"][sid]["bundle_path"]
        original = z.read(audio)
    # Control: the same bytes rewritten (a copy, a touch) are hashed once and stay warm.
    shutil.copyfile(cached, tmp_path / "copy.zip")
    os.replace(tmp_path / "copy.zip", cached)
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    st = cached.stat()
    assert json.loads((out / ".fixture-pack.json").read_text())["zip_stamp"] == [
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
        st.st_ino,
    ]
    # Same length, different bytes, in the zip and in the hydrated file alike: the
    # zip's CRCs agree with the file, so only the zip's own hash can tell.
    altered = bytes(b ^ 0xFF for b in original[-64:])
    altered = original[:-64] + altered
    _rewritten(cached, tmp_path / "evil.zip", lambda m: m, {audio: altered}, drop=(audio,))
    os.replace(tmp_path / "evil.zip", cached)
    (out / audio).write_bytes(altered)

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 4 and "not the zip pack.json describes" in got.stderr, got.stderr
    assert "sha256 mismatch" in got.stderr and not cached.exists(), got.stderr


def test_a_track_adopt_recorded_unanalyzed_does_not_reimport_every_run(tmp_path: Path) -> None:
    zpath, sid = _analyzed_zip(tmp_path)
    db = tmp_path / "state.db"
    with zipfile.ZipFile(zpath) as z:
        db.write_bytes(z.read("state/state.db"))
    con = sqlite3.connect(db)
    con.execute("DELETE FROM track_vendor_ids WHERE stable_id = ?", (sid,))  # the claim keeps no rekordbox link
    con.commit()
    con.close()
    unlinked = _rewritten(
        zpath, tmp_path / "unlinked.zip", lambda m: m, {"state/state.db": db.read_bytes()}, drop=("state/state.db",)
    )
    with zipfile.ZipFile(unlinked) as z:
        assert json.loads(z.read("manifest.json"))["tracks"][sid]["anlz"], "the claim stays in the manifest"
    tag = "fixture-pack-20261013-000144"
    assert _run(tmp_path, "adopt", "--zip", str(unlinked), "--tag", tag, "--allow-unanalyzed").returncode == 0
    assert json.loads((tmp_path / "shared" / tag / "pack.json").read_text())["unanalyzed"] == [sid]
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0

    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr


@pytest.mark.parametrize("damage", ["truncated", "same_size"])
def test_an_altered_state_file_means_import_again(tmp_path: Path, damage: str) -> None:
    data, sid = _library(tmp_path)
    lyrics = data / "state" / "lyrics-cache" / f"{sid}.json"
    lyrics.parent.mkdir(parents=True)
    lyrics.write_text(json.dumps({"lines": ["la la la"]}))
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
    tag = "fixture-pack-20261013-000145" if damage == "truncated" else "fixture-pack-20261013-000146"
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    hydrated = out / "state" / "lyrics-cache" / f"{sid}.json"
    original = hydrated.read_bytes()
    # Control: an untouched pack stays warm.
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    hydrated.write_bytes(original[:5] if damage == "truncated" else original.replace(b"la la la", b"no no no"))

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert "importing it again" in got.stderr and "lyrics-cache" in got.stderr, got.stderr
    assert hydrated.read_bytes() == original


def test_a_non_ascii_note_survives_an_ascii_locale(tmp_path: Path) -> None:
    zpath, _sid = _export(tmp_path)
    # A locale whose preferred encoding is ASCII, with Python's UTF-8 coercion off,
    # as a non-UTF-8 Windows or POSIX locale presents it.
    ascii_env = {"LC_ALL": "C", "LANG": "C", "PYTHONCOERCECLOCALE": "0", "PYTHONUTF8": "0"}
    probe = subprocess.run(
        [sys.executable, "-c", "import locale; print(locale.getpreferredencoding(False))"],
        capture_output=True,
        text=True,
        env={**os.environ, **ascii_env},
        check=True,
    )
    assert "utf" not in probe.stdout.lower(), probe.stdout
    env = {
        **os.environ,
        **ascii_env,
        "ODJ_FIXTURE_SHARED": str(tmp_path / "shared"),
        "ODJ_FIXTURE_CACHE": str(tmp_path / "cache"),
        "ODJ_FIXTURE_REPO": "invalid/./repo",
        "GH_TOKEN": "",
    }
    note = "deck \U0001f39b café"
    tag = "fixture-pack-20261013-000147"
    adopt = subprocess.run(
        [sys.executable, str(PACK), "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed", "--note", note],
        capture_output=True,
        env=env,
        check=False,
    )
    assert adopt.returncode == 0, adopt.stderr.decode("utf-8", "replace")
    assert json.loads((tmp_path / "shared" / tag / "pack.json").read_text(encoding="utf-8"))["note"] == note
    out = tmp_path / "out"
    for _ in range(2):  # the import, then the warm path reading the marker back
        got = subprocess.run(
            [sys.executable, str(PACK), "ensure", "--data-dir", str(out)], capture_output=True, env=env, check=False
        )
        assert got.returncode == 0, got.stderr.decode("utf-8", "replace")
    assert json.loads((out / ".fixture-pack.json").read_text(encoding="utf-8"))["note"] == note


def test_an_unlisted_member_is_held_to_the_zip_too(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)
    extra = f"state/stems/{sid}/extra.wav"
    bundle = _rewritten(zpath, tmp_path / "extra.zip", lambda m: m, {extra: b"RIFF" + b"\x01" * 64})
    tag = "fixture-pack-20261013-000148"
    assert _run(tmp_path, "adopt", "--zip", str(bundle), "--tag", tag, "--allow-unanalyzed").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    # Control: untouched, it stays warm.
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    (out / extra).write_bytes(b"RIFF" + b"\x02" * 64)

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0 and "importing it again" in got.stderr and "extra.wav" in got.stderr, got.stderr
    assert (out / extra).read_bytes() == b"RIFF" + b"\x01" * 64


def test_a_replaced_library_left_mid_delete_is_discarded_not_restored(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000149")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    imported = (out / "state" / "state.db").read_bytes()
    # What a run killed while deleting the library it replaced leaves: a partial copy.
    left = out / ".fixture-pack.discard-424242"
    (left / "state").mkdir(parents=True)
    (left / "state" / "state.db").write_text("partial")
    (left / ".moved").touch()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0 and "importing it again" not in got.stderr, got.stderr
    assert not left.exists()
    assert (out / "state" / "state.db").read_bytes() == imported


def test_a_restore_cut_short_keeps_the_library_the_scripts(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000151")
    data = tmp_path / "out"
    data.mkdir()
    # A pack-owned library a run moved aside, whose roots had not all moved yet when
    # it died (no .moved), and a root in data that blocks one rename back.
    aside = data / ".fixture-pack.old-424242"
    for root in ("audio", "state"):
        (aside / root).mkdir(parents=True)
        (aside / root / "keep").write_text("x")
    (aside / ".owned").touch()
    (data / ".fixture-pack.importing").write_text("fixture-pack-20261013-000151")
    blocker = data / "state"
    blocker.mkdir()
    (blocker / "in-the-way").write_text("y")

    first = _run(tmp_path, "ensure", "--data-dir", str(data))
    assert first.returncode != 0, first.stderr  # the restore stopped partway
    shutil.rmtree(blocker)

    got = _run(tmp_path, "ensure", "--data-dir", str(data))
    assert got.returncode == 0 and "no fixture pack wrote" not in got.stderr, got.stderr
    assert not aside.exists() and (data / ".fixture-pack.json").exists()


@pytest.mark.parametrize("owned", [True, False])
def test_a_put_back_killed_before_its_aside_is_gone_keeps_the_owner(tmp_path: Path, owned: bool) -> None:
    tag = "fixture-pack-20261013-000152" if owned else "fixture-pack-20261013-000153"
    _adopted(tmp_path, tag)
    data = tmp_path / "out"
    (data / "state").mkdir(parents=True)
    (data / "state" / "state.db").write_text("the earlier library, back in place")
    (data / ".fixture-pack.importing").write_text(tag)
    if owned:
        # Killed after the aside, OWNED inside it, became a discard dir.
        left = data / ".fixture-pack.discard-424242"
        left.mkdir()
        (left / ".owned").touch()
    else:
        # Killed after the roots went back, before the marker of a library only --force replaced went.
        left = data / ".fixture-pack.old-424242"
        left.mkdir()

    got = _run(tmp_path, "ensure", "--data-dir", str(data))
    assert not left.exists()
    if owned:
        assert got.returncode == 0 and "no fixture pack wrote" not in got.stderr, got.stderr
        assert (data / ".fixture-pack.json").exists()
    else:
        assert got.returncode == 2 and "no fixture pack wrote" in got.stderr, got.stderr
        assert (data / "state" / "state.db").read_text() == "the earlier library, back in place"
        assert not (data / ".fixture-pack.importing").exists()


@pytest.mark.parametrize("via", ["import", "ensure"])
def test_a_dangling_link_in_place_of_a_library_root_is_held_not_written_through(tmp_path: Path, via: str) -> None:
    zpath, _ = _export(tmp_path)
    if via == "ensure":
        assert (
            _run(
                tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000154", "--allow-unanalyzed"
            ).returncode
            == 0
        )
    out = tmp_path / "out"
    out.mkdir()
    target = out / "elsewhere"
    try:
        (out / "state").symlink_to(target)  # dangles: nothing is at its target yet
    except OSError as e:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symlink here: {e}")

    def go(*extra: str) -> subprocess.CompletedProcess[str]:
        if via == "import":
            return subprocess.run(
                [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out), *extra],
                capture_output=True,
                text=True,
                check=False,
            )
        return _run(tmp_path, "ensure", "--data-dir", str(out), *extra)

    got = go()
    assert got.returncode == 2 and "'state'" in got.stderr, got.stderr
    assert (out / "state").is_symlink() and not os.path.lexists(target), "neither the link nor its target may change"
    # Control: --force is the consent to replace it, and the link goes rather than
    # the import filling its target.
    forced = go("--force")
    assert forced.returncode == 0, forced.stderr
    assert not (out / "state").is_symlink() and (out / "state" / "state.db").is_file()
    assert not os.path.lexists(target)


def test_where_the_change_time_is_not_one_a_matching_zip_stamp_is_not_proof(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000155"
    zpath, sid = _export(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    cached = _cached_zip(tmp_path, tag)
    with zipfile.ZipFile(cached) as z:
        audio = json.loads(z.read("manifest.json"))["tracks"][sid]["bundle_path"]
        original = z.read(audio)
    # Same length, different bytes, in the zip and the hydrated file, and a stamp
    # that did not move: what a rewrite in place with its mtime set back leaves on
    # Windows, where nothing in the stamp counts changes.
    altered = original[:-64] + bytes(b ^ 0xFF for b in original[-64:])
    _rewritten(cached, tmp_path / "evil.zip", lambda m: m, {audio: altered}, drop=(audio,))
    os.replace(tmp_path / "evil.zip", cached)
    (out / audio).write_bytes(altered)
    marker = out / ".fixture-pack.json"
    st = cached.stat()
    marker.write_text(
        json.dumps(
            {**json.loads(marker.read_text()), "zip_stamp": [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]}
        )
    )
    # Control: where the change time is one, a matching stamp is trusted without
    # hashing (it cannot match after a rewrite there), so this run stays warm.
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr

    # Windows always sets APPDATA, which the app's path module reads on import.
    got = subprocess.run(
        [sys.executable, "-c", _AS_WINDOWS, str(PACK), "ensure", "--data-dir", str(out)],
        capture_output=True,
        text=True,
        env={**_env(tmp_path), "APPDATA": str(tmp_path / "appdata")},
        check=False,
    )
    assert got.returncode == 4 and "sha256 mismatch" in got.stderr, got.stderr
    assert not cached.exists()


@pytest.mark.parametrize("named", ["starting", "old"])
@pytest.mark.parametrize("marked", [True, False])
def test_a_run_killed_while_setting_up_its_aside_leaves_the_dir_the_scripts(
    tmp_path: Path, named: str, marked: bool
) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000156")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    # Planted: a re-import of a pack-owned dir killed after its marker went and
    # its own .importing was written, while the aside was still being set up.
    (out / ".fixture-pack.json").unlink()
    (out / ".fixture-pack.importing").write_text("fixture-pack-20261013-000156")
    left = out / f".fixture-pack.{named}-99999"
    left.mkdir()
    if marked:
        (left / ".owned").touch()

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    if named == "starting" or marked:
        # Where ensure sets an aside up, and the aside it publishes: both resume.
        assert got.returncode == 0 and "refusing" not in got.stderr, got.stderr
        assert (out / "state" / "state.db").is_file() and (out / ".fixture-pack.json").is_file()
        assert not left.exists()
    else:
        # Control: an aside published without its marker takes the dir for a
        # user's, which is why one is never published that way.
        assert got.returncode == 2 and "refusing" in got.stderr, got.stderr


@pytest.mark.parametrize(
    "moved_to", ["/PIONEER/USBANLZ/fff/00000000-0000/ANLZ0000.DAT", "/Users/dev/elsewhere/ANLZ0000.DAT", None]
)
def test_check_and_import_refuse_a_rekordbox_row_that_does_not_reach_its_bundled_anlz(
    tmp_path: Path, moved_to: str | None
) -> None:
    zpath, sid = _analyzed_zip(tmp_path)
    plain = tmp_path / "master.plain.db"
    with zipfile.ZipFile(zpath) as z:
        assert json.loads(z.read("manifest.json"))["tracks"][sid]["anlz"], "the export carries ANLZ for the track"
        plain.write_bytes(z.read("master.plain.db"))
    con = sqlite3.connect(plain)
    changed = con.execute("UPDATE djmdContent SET AnalysisDataPath=? WHERE rb_local_deleted=0", (moved_to,)).rowcount
    con.commit()
    con.close()
    assert changed >= 1
    bad = _rewritten(
        zpath, tmp_path / "bad.zip", lambda m: m, {"master.plain.db": plain.read_bytes()}, drop=("master.plain.db",)
    )
    for cmd in (["check", "--zip", str(bad)], ["import", "--zip", str(bad), "--data-dir", str(tmp_path / "out")]):
        got = subprocess.run([sys.executable, str(FIXTURE), *cmd], capture_output=True, text=True, check=False)
        assert got.returncode == 2 and "does not reach its bundled ANLZ" in got.stderr, got.stderr
    assert not (tmp_path / "out" / "state").exists()
    # Control: the export as written passes both.
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(zpath)], check=False).returncode == 0
    assert (
        subprocess.run(
            [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(tmp_path / "out")],
            check=False,
        ).returncode
        == 0
    )


def test_a_track_whose_rekordbox_row_is_gone_is_unanalyzed_not_refused(tmp_path: Path) -> None:
    zpath, sid = _analyzed_zip(tmp_path)
    plain = tmp_path / "master.plain.db"
    with zipfile.ZipFile(zpath) as z:
        plain.write_bytes(z.read("master.plain.db"))
    con = sqlite3.connect(plain)
    con.execute("UPDATE djmdContent SET rb_local_deleted=1, AnalysisDataPath=NULL")
    con.commit()
    con.close()
    gone = _rewritten(
        zpath, tmp_path / "gone.zip", lambda m: m, {"master.plain.db": plain.read_bytes()}, drop=("master.plain.db",)
    )
    # No live row means no analysis the app reads, which adopt records rather than
    # the importer refusing: the same shape as a track with no rekordbox link.
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(gone)], capture_output=True, text=True, check=False
    )
    assert got.returncode == 0, got.stderr
    tag = "fixture-pack-20261013-000157"
    assert _run(tmp_path, "adopt", "--zip", str(gone), "--tag", tag, "--allow-unanalyzed").returncode == 0
    assert json.loads((tmp_path / "shared" / tag / "pack.json").read_text())["unanalyzed"] == [sid]
