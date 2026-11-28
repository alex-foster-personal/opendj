"""Bundle member guards, publish checks, and audio location rules.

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


@pytest.mark.skipif(os.name == "nt", reason="? and # are not legal in Windows file names")
def test_export_reads_a_library_under_a_path_with_uri_characters(tmp_path: Path) -> None:
    data, sid = _library(tmp_path)
    odd = tmp_path / "a?b#c" / "data"
    shutil.copytree(data, odd)
    zpath = tmp_path / "x.zip"
    got = subprocess.run(
        [
            sys.executable,
            str(FIXTURE),
            "export",
            "--data-dir",
            str(odd),
            "--ids",
            sid,
            "--out",
            str(zpath),
            "--allow-unanalyzed",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    with zipfile.ZipFile(zpath) as z:
        assert sid in json.loads(z.read("manifest.json"))["tracks"]


def test_pack_json_ids_must_be_the_zips_own(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000053"
    _adopted(tmp_path, tag)
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    for tier in ("shared", "cache"):
        meta_path = tmp_path / tier / tag / "pack.json"
        meta_path.write_text(json.dumps(json.loads(meta_path.read_text()) | {"stable_ids": ["someone-else"]}))
    got = _run(tmp_path, "ensure", "--data-dir", str(out), "--print-env")
    assert got.returncode == 4, got.stdout + got.stderr
    assert "different tracks" in got.stderr
    assert "someone-else" not in got.stdout
    # The shared copy disagreed with its own zip too, so it went; a rerun finds no
    # pack rather than recopying the same bad sidecar and failing forever.
    assert not (tmp_path / "shared" / tag / "pack.json").exists()
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 3


def test_a_bad_session_pack_json_keeps_a_shared_copy_that_describes_its_zip(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000057"
    _adopted(tmp_path, tag)
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    local = tmp_path / "cache" / tag / "pack.json"
    local.write_text(json.dumps(json.loads(local.read_text()) | {"stable_ids": ["someone-else"]}))
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 4 and "different tracks" in got.stderr, got.stderr
    assert (tmp_path / "shared" / tag / "pack.json").exists()
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0


def test_a_relative_data_dir_is_published_resolved(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000054")
    env = {
        **os.environ,
        "ODJ_FIXTURE_SHARED": str(tmp_path / "shared"),
        "ODJ_FIXTURE_CACHE": str(tmp_path / "cache"),
        "ODJ_FIXTURE_REPO": "invalid/./repo",
        "GH_TOKEN": "",
    }
    got = subprocess.run(
        [sys.executable, str(PACK), "ensure", "--data-dir", "rel-out", "--print-env"],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    printed = dict(line.split("=", 1) for line in got.stdout.splitlines())
    assert shlex.split(printed["ODJ_FIXTURE_DATA_DIR"])[0] == str((tmp_path / "rel-out").resolve())
    current = tmp_path / "cache" / "current"
    assert current.resolve() == (tmp_path / "rel-out").resolve()


def test_a_member_that_is_also_a_directory_is_refused_before_any_removal(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    clash = _rewritten(zpath, tmp_path / "clash.zip", lambda m: m, {"audio": b"x"})
    got = _run(tmp_path, "adopt", "--zip", str(clash), "--tag", "fixture-pack-20261013-000055", "--allow-unanalyzed")
    assert got.returncode == 2 and "both a file and a directory" in got.stderr, got.stderr
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    got2 = subprocess.run(
        [*imp, str(clash), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
    )
    assert got2.returncode == 2 and "both a file and a directory" in got2.stderr, got2.stderr
    assert keep.exists()
    # Control: directory entries, including one for a directory that holds files, are not clashes.
    with_dir = _rewritten(zpath, tmp_path / "dir.zip", lambda m: m, {"audio/extra/": b"", "audio/": b""})
    assert subprocess.run([*imp, str(with_dir), "--data-dir", str(tmp_path / "d")], check=False).returncode == 0
    assert (tmp_path / "d" / "audio" / "extra").is_dir()


def test_a_cached_zip_with_a_malformed_manifest_is_dropped_not_crashed_on(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000056"
    _adopted(tmp_path, tag)
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    cached = tmp_path / "cache" / tag / "odj-fixture.zip"
    bad = _rewritten(cached, tmp_path / "bad.zip", lambda m: m | {"tracks": list(m["tracks"])})
    shutil.copyfile(bad, cached)
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 4 and "sha256 mismatch" in got.stderr, got.stderr
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0


@pytest.mark.parametrize(
    "extra",
    [
        {"AUDIO/x.wav": b"x", "audio/X.wav": b"y"},
        {"audio\\x.wav": b"x"},
        {"audio/\u00e9.wav": b"x", "audio/e\u0301.wav": b"y"},
        {"audio/\u00c9/x.wav": b"x", "audio/e\u0301": b"y"},
    ],
)
def test_members_that_collide_on_windows_or_macos_are_refused(tmp_path: Path, extra: dict[str, bytes]) -> None:
    zpath, _ = _export(tmp_path)
    bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, extra)
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(bad)], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and any(
        w in got.stderr for w in ("case-insensitive", "backslash", "file and a directory")
    ), got.stderr
    # Control: names that differ in more than case or Unicode spelling still pass.
    ok = _rewritten(
        zpath,
        tmp_path / "ok.zip",
        lambda m: m,
        {"audio/x1.wav": b"x", "audio/x2.wav": b"y", "audio/\u00e9.wav": b"x", "audio/e.wav": b"y"},
    )
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(ok)], check=False).returncode == 0


def test_member_names_that_alias_one_path_are_refused(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    with zipfile.ZipFile(zpath) as z:
        audio = next(n for n in z.namelist() if n.startswith("audio/") and not n.endswith("/"))
    check = [sys.executable, str(FIXTURE), "check", "--zip"]
    for alias in (
        audio.replace("audio/", "audio/./"),
        audio.replace("audio/", "audio/x/../"),
        audio.replace("audio/", "audio//"),
    ):
        bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, {alias: b"overwrite"})
        got = subprocess.run([*check, str(bad)], capture_output=True, text=True, check=False)
        assert got.returncode == 2 and "not canonical" in got.stderr, (alias, got.stderr)
    # Control: the untouched export is canonical.
    assert subprocess.run([*check, str(zpath)], check=False).returncode == 0


def test_a_bundle_path_naming_a_directory_entry_is_refused(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)

    def to_dir(m: dict) -> dict:
        m["tracks"][sid]["bundle_path"] = "audio/"
        return m

    bad = _rewritten(zpath, tmp_path / "bad.zip", to_dir, {"audio/": b""})
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(bad)], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and "not bundled members" in got.stderr, got.stderr


def test_publish_refuses_when_github_cannot_confirm_the_repo_is_private(tmp_path: Path) -> None:
    # The real gh against a repo that cannot resolve (or no gh at all): privacy is
    # unconfirmed, so publish stops before it exports or uploads anything.
    empty = tmp_path / "empty-data"
    empty.mkdir()
    got = _run(tmp_path, "publish", "--data-dir", str(empty), "--tag", "fixture-pack-20261013-000101")
    assert got.returncode == 2 and "cannot confirm invalid/./repo is private" in got.stderr, got.stderr
    assert "no state.db" not in got.stderr  # the privacy check ran before export


def test_a_state_db_the_import_writes_cannot_apply_to_is_refused_before_any_removal(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    bad = _with_master_db(
        zpath, tmp_path / "bad.zip", "ALTER TABLE tracks RENAME COLUMN file_path TO fp", member="state/state.db"
    )
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    out = tmp_path / "out"
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    got = subprocess.run(
        [*imp, str(bad), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and "state.db is not readable" in got.stderr, got.stderr
    assert keep.exists()


@pytest.mark.parametrize(("location", "packed"), [("tombstoned", False), ("other-machine", False), ("live-here", True)])
def test_export_takes_audio_only_where_the_app_would_play_it(tmp_path: Path, location: str, packed: bool) -> None:
    data, sid = _library(tmp_path)
    con = sqlite3.connect(data / "state" / "state.db")
    (orig,) = con.execute("SELECT file_path FROM tracks WHERE stable_id=?", (sid,)).fetchone()
    moved = Path(orig).with_name("moved.wav")
    Path(orig).rename(moved)  # the track's own path is now gone; only the location row reaches the audio
    con.execute(
        "UPDATE track_locations SET file_path=?, deleted_at=?, machine_id=COALESCE(?, machine_id) WHERE stable_id=?",
        (
            str(moved),
            "2026-10-13T00:00:00+00:00" if location == "tombstoned" else None,
            "someone-elses-machine" if location == "other-machine" else None,
            sid,
        ),
    )
    con.commit()
    con.close()
    got = subprocess.run(
        [
            sys.executable,
            str(FIXTURE),
            "export",
            "--data-dir",
            str(data),
            "--ids",
            sid,
            "--out",
            str(tmp_path / "x.zip"),
            "--allow-unanalyzed",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if packed:
        assert got.returncode == 0, got.stderr
    else:
        assert got.returncode == 2 and "no playable audio" in got.stderr, got.stderr


@pytest.mark.parametrize("mapped", [True, "library", False])
def test_export_reads_audio_through_the_path_map_and_keeps_the_stored_path(tmp_path: Path, mapped: bool | str) -> None:
    data, sid = _library(tmp_path)
    con = sqlite3.connect(data / "state" / "state.db")
    (stored,) = con.execute("SELECT file_path FROM tracks WHERE stable_id=?", (sid,)).fetchone()
    con.close()
    old_dir = Path(stored).parent
    new_dir = tmp_path / "relocated"
    old_dir.rename(new_dir)  # the library moved; only path-map.json knows where
    env = {k: v for k, v in os.environ.items() if k not in ("MDT_PATH_MAP", "MDT_DATA_DIR")}
    entries = json.dumps({"entries": [{"from": str(old_dir), "to": str(new_dir)}]})
    if mapped == "library":
        # The selected library's own map, which production loads for that data dir.
        (data / "path-map.json").write_text(entries)
    elif mapped:
        pm = tmp_path / "path-map.json"
        pm.write_text(entries)
        env["MDT_PATH_MAP"] = str(pm)
    zpath = tmp_path / "x.zip"
    got = subprocess.run(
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
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if not mapped:
        # Control: without the map the app could not play it, so neither may export.
        assert got.returncode == 2 and "no playable audio" in got.stderr, got.stderr
        return
    assert got.returncode == 0, got.stderr
    with zipfile.ZipFile(zpath) as z:
        row = json.loads(z.read("manifest.json"))["tracks"][sid]
        assert z.read(row["bundle_path"]) == (new_dir / Path(stored).name).read_bytes()
    # The databases hold the stored path, so import's rewrite must key on it.
    assert row["original_path"] == stored
    out = tmp_path / "out"
    assert (
        subprocess.run(
            [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out)], check=False
        ).returncode
        == 0
    )
    con = sqlite3.connect(out / "state" / "state.db")
    locs = [r[0] for r in con.execute("SELECT file_path FROM track_locations WHERE stable_id=?", (sid,))]
    con.close()
    assert locs == [str((out / row["bundle_path"]).resolve())]


def test_a_bundle_path_that_is_not_bundled_audio_is_refused(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)

    def to_db(m: dict) -> dict:
        m["tracks"][sid]["bundle_path"] = "state/state.db"
        return m

    bad = _rewritten(zpath, tmp_path / "bad.zip", to_db)
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(bad)], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and "not under audio/" in got.stderr, got.stderr


def test_adopt_refuses_bundled_audio_the_app_would_not_play(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)
    with zipfile.ZipFile(zpath) as z:
        audio = json.loads(z.read("manifest.json"))["tracks"][sid]["bundle_path"]
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(bad, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, b"not audio at all" if item.filename == audio else src.read(item))
    got = _run(tmp_path, "adopt", "--zip", str(bad), "--tag", "fixture-pack-20261013-000059", "--allow-unanalyzed")
    assert got.returncode == 2 and "would not play" in got.stderr, got.stderr
    # Control: the untouched export's audio passes the same probe.
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000100", "--allow-unanalyzed"
        ).returncode
        == 0
    )


@pytest.mark.parametrize(
    "name",
    [
        "audio/con.mp3",
        "audio/Aux",
        "state/foo:bar",
        "audio/x.wav.",
        "audio/x ",
        "audio/lpt1.json",
        "audio/" + "a" * 252 + ".wav",
        "audio/" + "\u00e9" * 128 + ".wav",
    ],
)
def test_member_names_windows_cannot_create_are_refused(tmp_path: Path, name: str) -> None:
    zpath, _ = _export(tmp_path)
    bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, {name: b"x"})
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "check", "--zip", str(bad)], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and "cannot be created on every platform" in got.stderr, got.stderr
    # Control: names that merely contain a reserved word pass.
    ok = _rewritten(
        zpath,
        tmp_path / "ok.zip",
        lambda m: m,
        {"audio/console.mp3": b"x", "state/com10.json": b"y", "audio/" + "a" * 251 + ".wav": b"z"},
    )
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(ok)], check=False).returncode == 0


def test_repeated_ids_export_once(tmp_path: Path) -> None:
    data, sid = _library(tmp_path)
    zpath = tmp_path / "x.zip"
    got = subprocess.run(
        [
            sys.executable,
            str(FIXTURE),
            "export",
            "--data-dir",
            str(data),
            "--ids",
            f"{sid},{sid}",
            "--out",
            str(zpath),
            "--allow-unanalyzed",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(zpath)], check=False).returncode == 0


def test_a_file_and_a_directory_entry_with_one_name_are_refused(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    check = [sys.executable, str(FIXTURE), "check", "--zip"]
    for extra in ({"audio/extra": b"x", "audio/extra/": b""}, {"audio/extra": b"x", "audio/EXTRA/": b""}):
        bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, extra)
        got = subprocess.run([*check, str(bad)], capture_output=True, text=True, check=False)
        assert got.returncode == 2 and "both a file and a directory" in got.stderr, (extra, got.stderr)
    # Control: a directory entry alone, and one beside an unrelated file, pass.
    ok = _rewritten(zpath, tmp_path / "ok.zip", lambda m: m, {"audio/extra/": b"", "audio/extras": b"x"})
    assert subprocess.run([*check, str(ok)], check=False).returncode == 0


def test_adopt_of_a_file_that_is_not_a_bundle_leaves_nothing_behind(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    not_zip = tmp_path / "notes.txt"
    not_zip.write_text("not a zip")
    no_manifest = tmp_path / "bare.zip"
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(no_manifest, "w") as dst:
        for name in src.namelist():
            if name != "manifest.json":
                dst.writestr(name, src.read(name))
    shared = tmp_path / "shared"
    for i, bad in enumerate((not_zip, no_manifest)):
        tag = f"fixture-pack-20261013-00011{i}"
        got = _run(tmp_path, "adopt", "--zip", str(bad), "--tag", tag)
        assert got.returncode == 2 and "not a fixture bundle" in got.stderr, got.stderr
        assert not (shared / tag).exists(), bad.name
    # Control: the tag is still free, so the real bundle adopts under it.
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000112", "--allow-unanalyzed"
        ).returncode
        == 0
    )
    assert (shared / "fixture-pack-20261013-000112" / "pack.json").exists()


def test_a_member_path_too_long_to_create_is_refused_before_anything_is_removed(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    deep = "audio/" + "/".join(["a" * 240] * 3) + "/x.bin"  # every component is valid
    bad = _rewritten(zpath, tmp_path / "bad.zip", lambda m: m, {deep: b"x"})
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    for cmd in (
        [sys.executable, str(FIXTURE), "check", "--zip", str(bad)],
        [*imp, str(bad), "--data-dir", str(out), "--force"],
    ):
        got = subprocess.run(cmd, capture_output=True, text=True, check=False)
        assert got.returncode == 2 and "longer than" in got.stderr, got.stderr
    assert keep.exists()
    # Control: a deep name within the cap imports.
    nested = "audio/" + "/".join(["b" * 200] * 2) + "/y.bin"
    ok = _rewritten(zpath, tmp_path / "ok.zip", lambda m: m, {nested: b"y"})
    assert subprocess.run([*imp, str(ok), "--data-dir", str(tmp_path / "short")], check=False).returncode == 0
    assert (tmp_path / "short" / nested).is_file()


def test_a_data_dir_too_long_for_sqlite_is_refused_before_anything_is_removed(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    imp = [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir"]
    long_dir = tmp_path.joinpath(*["d" * 200] * 3)
    long_dir.mkdir(parents=True)
    keep = long_dir / "audio" / "keep.wav"
    keep.parent.mkdir()
    keep.write_text("x")
    (long_dir / "state").mkdir()
    (long_dir / "state" / "state.db").write_text("earlier")
    got = subprocess.run([*imp, str(long_dir), "--force"], capture_output=True, text=True, check=False)
    assert got.returncode == 2 and "SQLite cannot open" in got.stderr, got.stderr
    assert keep.exists()
    # Control: the same bundle imports under a short data dir.
    assert subprocess.run([*imp, str(tmp_path / "short")], check=False).returncode == 0


def test_import_rewrites_only_the_tracks_own_rekordbox_row(tmp_path: Path) -> None:
    zpath, sid = _analyzed_zip(tmp_path)
    with zipfile.ZipFile(zpath) as z:
        original = json.loads(z.read("manifest.json"))["tracks"][sid]["original_path"]
    # Another library row that happens to share the track's stored path.
    shared = _with_master_db(
        zpath,
        tmp_path / "shared-path.zip",
        f"INSERT INTO djmdContent VALUES ('88', '{original}', '', '', 1, '', NULL, 0)",
    )
    out = tmp_path / "out"
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(shared), "--data-dir", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    con = sqlite3.connect(out / "master.plain.db")
    rows = dict(con.execute("SELECT ID, FolderPath FROM djmdContent").fetchall())
    con.close()
    assert rows["88"] == original  # left alone
    assert Path(rows["77"]).is_relative_to(out) and Path(rows["77"]).is_file()  # control: the track's own row moved
    # The track's own row moves even when its FolderPath is stale (export found the
    # audio another way), since it is identified by rekordbox id, not by path.
    stale = _with_master_db(
        zpath, tmp_path / "stale.zip", "UPDATE djmdContent SET FolderPath='/Volumes/gone/a.wav' WHERE ID='77'"
    )
    out2 = tmp_path / "out2"
    assert (
        subprocess.run(
            [sys.executable, str(FIXTURE), "import", "--zip", str(stale), "--data-dir", str(out2)], check=False
        ).returncode
        == 0
    )
    con = sqlite3.connect(out2 / "master.plain.db")
    moved = con.execute("SELECT FolderPath FROM djmdContent WHERE ID='77'").fetchone()[0]
    con.close()
    assert Path(moved).is_relative_to(out2) and Path(moved).is_file(), moved


def test_a_pack_copied_under_another_tag_is_not_resolved_as_that_tag(tmp_path: Path) -> None:
    old = "fixture-pack-20261013-000120"
    _adopted(tmp_path, old)
    shutil.copytree(tmp_path / "shared" / old, tmp_path / "shared" / "fixture-pack-20261013-000121")
    got = _run(tmp_path, "ensure", "--print-env")
    assert got.returncode == 0, got.stderr
    assert f"ODJ_FIXTURE_TAG={old}" in got.stdout, got.stdout
    # Control: asking for the alias by name finds no pack there.
    assert _run(tmp_path, "ensure", "--tag", "fixture-pack-20261013-000121").returncode == 3
