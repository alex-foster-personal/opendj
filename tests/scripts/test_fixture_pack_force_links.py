"""Forced import, symlinks, platform edges, and stems export.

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


@pytest.mark.parametrize("collides", [True, False])
def test_an_aside_whose_import_never_started_never_clears_the_dir(tmp_path: Path, collides: bool) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000158")
    lib = tmp_path / "user-lib"
    lib.mkdir()
    # An aside an unowned --force run moved whole and was killed before writing its
    # importing marker: the import never ran, so nothing in lib is its output.
    aside = lib / ".fixture-pack.old-424242"
    (aside / "state").mkdir(parents=True)
    (aside / "state" / "state.db").write_bytes(b"the library moved aside")
    (aside / ".moved").touch()
    if collides:
        (lib / "state").mkdir()
        (lib / "state" / "state.db").write_bytes(b"a library in its place")

    got = _run(tmp_path, "ensure", "--data-dir", str(lib))
    assert got.returncode == 2, got.stderr
    if collides:
        assert "refusing to choose" in got.stderr, got.stderr
        assert (lib / "state" / "state.db").read_bytes() == b"a library in its place"
        assert (aside / "state" / "state.db").read_bytes() == b"the library moved aside"
    else:
        # Control: with nothing in its place it goes back, and is then the user's.
        assert "refusing to overwrite" in got.stderr, got.stderr
        assert (lib / "state" / "state.db").read_bytes() == b"the library moved aside"
        assert not aside.exists() and not (lib / ".fixture-pack.importing").exists()


def test_a_location_row_added_since_the_import_reimports(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000159"
    zpath, sid = _export(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    db = out / "state" / "state.db"
    con = sqlite3.connect(db)
    own = con.execute("SELECT file_path FROM tracks WHERE stable_id=?", (sid,)).fetchone()[0]
    assert "track_locations" in {r for (r,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    other = tmp_path / "other.wav"
    shutil.copyfile(own, other)
    # Control: a row naming the unpacked file is that same audio, whoever adds it.
    con.execute(
        "INSERT INTO track_locations (stable_id, kind, role, file_path, created_at, updated_at)"
        " VALUES (?, 'local', 'alternate', ?, '2026-10-13T00:00:00Z', '2026-10-13T00:00:00Z')",
        (sid, own),
    )
    con.commit()
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr
    # A row naming other bytes is a file the app's picker may play instead.
    con.execute(
        "INSERT INTO track_locations (stable_id, kind, role, file_path, created_at, updated_at)"
        " VALUES (?, 'local', 'alternate', ?, '2026-10-13T00:00:00Z', '2026-10-13T00:00:00Z')",
        (sid, str(other)),
    )
    con.commit()
    con.close()
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0 and "importing it again" in got.stderr, got.stderr
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM track_locations WHERE file_path=?", (str(other),)).fetchone()[0] == 0
    con.close()
    # A marker from before the record imports once, then stays warm.
    marker = out / ".fixture-pack.json"
    m = json.loads(marker.read_text())
    del m["track_location_rows"]
    marker.write_text(json.dumps(m))
    assert "importing it again" in _run(tmp_path, "ensure", "--data-dir", str(out)).stderr
    again = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert again.returncode == 0 and "importing it again" not in again.stderr, again.stderr


def test_import_keeps_only_the_tracks_own_location(tmp_path: Path) -> None:
    data, sid = _library(tmp_path)
    con = sqlite3.connect(data / "state" / "state.db")
    _location_row(con, sid, "/Users/dev/Music/another copy.wav")  # a second copy on the publisher's machine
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
    out = tmp_path / "out"
    assert (
        subprocess.run(
            [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out)], check=False
        ).returncode
        == 0
    )
    con = sqlite3.connect(out / "state" / "state.db")
    own = con.execute("SELECT file_path FROM tracks WHERE stable_id=?", (sid,)).fetchone()[0]
    paths = [r[0] for r in con.execute("SELECT file_path FROM track_locations WHERE stable_id=?", (sid,))]
    con.close()
    assert paths and set(paths) == {own}, paths


@pytest.mark.parametrize(
    "change",
    [
        "machine_id = 'another-mac'",
        "deleted_at = '2026-10-13T00:00:01Z'",
        "available = 1",
        "role = 'primary'",
        "created_at = '2000-01-01T00:00:00Z'",
    ],
)
def test_a_location_row_an_older_importer_left_is_pinned_by_every_field_the_picker_reads(
    tmp_path: Path, change: str
) -> None:
    tag = "fixture-pack-20261013-000200"
    zpath, sid = _export(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    # Planted: what an older importer left, a row naming another copy, recorded
    # in the marker as the import's own.
    db = out / "state" / "state.db"
    con = sqlite3.connect(db)
    _location_row(con, sid, "/Users/dev/Music/another copy.wav")
    con.commit()
    con.close()
    marker = out / ".fixture-pack.json"
    m = json.loads(marker.read_text())
    assert m["track_location_rows"] == [], "the current importer leaves no such row"
    rows = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json, runpy, sys; ns = runpy.run_path(sys.argv[1]);"
            " print(json.dumps(ns['_location_rows'](*map(__import__('pathlib').Path, sys.argv[2:3]),"
            " json.loads(sys.argv[3]), __import__('pathlib').Path(sys.argv[4]))))",
            str(PACK),
            str(db),
            json.dumps({sid: json.loads(zipfile.ZipFile(zpath).read("manifest.json"))["tracks"][sid]["bundle_path"]}),
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    marker.write_text(json.dumps({**m, "track_location_rows": json.loads(rows)}))
    warm = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert warm.returncode == 0 and "importing it again" not in warm.stderr, warm.stderr  # control: unchanged
    con = sqlite3.connect(db)
    assert con.execute(f"UPDATE track_locations SET {change} WHERE file_path LIKE '%another copy%'").rowcount == 1
    con.commit()
    con.close()
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0 and "importing it again" in got.stderr, got.stderr


@pytest.mark.parametrize("own_map", [False, True])
def test_printed_env_resolves_the_unpacked_audio_where_a_mac_home_would_be_refused(
    tmp_path: Path, own_map: bool
) -> None:
    zpath, sid = _export(tmp_path)
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000201", "--allow-unanalyzed"
        ).returncode
        == 0
    )
    out = tmp_path / "user-lib"
    out.mkdir()
    # An entry for a dir above the data dir, listed first: production orders by prefix length.
    theirs = {"from": str(out.resolve().parent), "to": str(tmp_path / "elsewhere")}
    # Entries for the data dir itself and for a path inside it would win over the
    # identity (an equal prefix by file order, a nested one by length): they go.
    shadows = [
        {"from": str(out.resolve()), "to": str(tmp_path / "old")},
        {"from": str(out.resolve() / "audio") + "/", "to": str(tmp_path / "old-audio")},
    ]
    if own_map:  # a library's own map must keep applying
        (out / "path-map.json").write_text(json.dumps({"entries": [*shadows, theirs]}))
    got = _run(tmp_path, "ensure", "--data-dir", str(out), "--print-env")
    assert got.returncode == 0, got.stderr
    env = {**os.environ, **{k: shlex.split(v)[0] for k, v in (line.split("=", 1) for line in got.stdout.splitlines())}}
    con = sqlite3.connect(out / "state" / "state.db")
    (stored,) = con.execute("SELECT file_path FROM tracks WHERE stable_id=?", (sid,)).fetchone()
    con.close()

    def resolve() -> str | None:
        r = subprocess.run(
            [sys.executable, "-c", _REWRITE, stored], capture_output=True, text=True, cwd=ROOT, env=env, check=False
        )
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    assert resolve() == stored
    entries = json.loads((out / "path-map.json").read_text())["entries"]
    assert (theirs in entries) is own_map
    assert [e for e in entries if e in shadows] == []
    # A warm run adds nothing.
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    assert json.loads((out / "path-map.json").read_text())["entries"] == entries
    # Control: without the entry the map rewrites nothing, which remote mode refuses.
    (out / "path-map.json").write_text(json.dumps({"entries": [theirs] if own_map else []}))
    assert resolve() == (
        str(tmp_path / "elsewhere" / Path(stored).relative_to(out.resolve().parent)) if own_map else None
    )


def test_the_published_pack_serves_its_real_tracks_and_analysis() -> None:
    """The locked real fixture: the newest published pack, sha256-verified by ensure.

    The tests above build their rekordbox side, because a real library cannot
    enter this repository. This one reads a real one where a pack is reachable
    (the project tier or this machine's cache; GitHub is never asked, so CI
    never downloads private audio), through the production resolvers, under the
    env ensure prints. Where no pack is reachable it reports UNAVAILABLE.
    """
    env = {**os.environ, "ODJ_FIXTURE_REPO": "invalid/./repo", "GH_TOKEN": ""}
    got = subprocess.run(
        [sys.executable, str(PACK), "ensure", "--print-env"], capture_output=True, text=True, env=env, check=False
    )
    if got.returncode == 3:
        pytest.skip(f"UNAVAILABLE: no fixture pack reachable here ({got.stderr.strip()[-200:]})")
    assert got.returncode == 0, got.stderr
    served = {k: shlex.split(v)[0] for k, v in (line.split("=", 1) for line in got.stdout.splitlines())}
    ids = served["ODJ_FIXTURE_IDS"].split(",")
    data = served["ODJ_FIXTURE_DATA_DIR"]
    meta = json.loads((Path(data) / ".fixture-pack.json").read_text())
    r = subprocess.run(
        [sys.executable, "-c", _SERVE_CHECK, data, ",".join(ids)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={**os.environ, **served},
        check=False,
    )
    assert r.returncode == 0, r.stderr
    audio, anlz = json.loads(r.stdout)
    assert audio == len(ids) > 0
    assert anlz == len(ids) - len(meta.get("unanalyzed") or [])


@pytest.mark.parametrize("over_a_library", [False, True])
def test_a_path_map_entry_the_app_refuses_fails_ensure_and_is_left_alone(tmp_path: Path, over_a_library: bool) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000202")
    out = tmp_path / "user-lib"
    out.mkdir()
    force = []
    if over_a_library:  # refused before the library is moved aside, not after the import replaced it
        (out / "audio").mkdir()
        (out / "audio" / "keep.wav").write_text("x")
        force = ["--force"]
    bad = json.dumps({"entries": [{"from": "/other"}]})  # no "to": production load_path_map raises
    (out / "path-map.json").write_text(bad)
    got = _run(tmp_path, "ensure", "--data-dir", str(out), "--print-env", *force)
    assert got.returncode == 2 and "an entry the app refuses" in got.stderr, got.stderr
    assert got.stdout == ""  # no env is advertised for a library the app could not load
    assert (out / "path-map.json").read_text() == bad
    assert sorted(p.name for p in out.iterdir()) == (
        ["audio", "path-map.json"] if over_a_library else ["path-map.json"]
    )
    if over_a_library:
        assert (out / "audio" / "keep.wav").read_text() == "x"
    # Control: once the entry is whole, the same library is served.
    (out / "path-map.json").write_text(json.dumps({"entries": [{"from": "/other", "to": str(tmp_path / "x")}]}))
    assert _run(tmp_path, "ensure", "--data-dir", str(out), *force).returncode == 0
    # A map broken after the import stops the warm path too, rather than advertise the library.
    (out / "path-map.json").write_text(bad)
    warm = _run(tmp_path, "ensure", "--data-dir", str(out), "--print-env")
    assert warm.returncode == 2 and "an entry the app refuses" in warm.stderr and warm.stdout == "", warm.stderr


def test_a_forced_import_replaces_a_library_root_that_is_a_link_out_of_the_data_dir(tmp_path: Path) -> None:
    zpath, _sid = _export(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep").write_text("x")
    (out / "state").symlink_to(elsewhere, target_is_directory=True)
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out), "--force"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 0, got.stderr
    assert not (out / "state").is_symlink() and (out / "state" / "state.db").is_file()
    assert sorted(p.name for p in elsewhere.iterdir()) == ["keep"]  # the link went, never what it pointed at
    # Control: without --force the link is still held, not written through.
    again = tmp_path / "again"
    again.mkdir()
    (again / "state").symlink_to(elsewhere, target_is_directory=True)
    held = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(again)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert held.returncode == 2 and "already holds" in held.stderr, held.stderr


@pytest.mark.parametrize("force", [False, True])
def test_names_with_the_scripts_prefixes_in_an_unowned_dir_are_left_without_force(tmp_path: Path, force: bool) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000203")
    out = tmp_path / "user-dir"
    mine = [out / ".fixture-pack.discard-1", out / ".fixture-pack.starting-1"]
    for d in mine:
        d.mkdir(parents=True)
        (d / "keep").write_text("x")
    got = _run(tmp_path, "ensure", "--data-dir", str(out), *(["--force"] if force else []))
    assert got.returncode == 0, got.stderr
    # No marker says the script wrote anything here, so only --force lets it sweep them.
    assert [d.exists() for d in mine] == [not force, not force]
    # Control: once the dir is the script's (the marker is there now), its leftovers go.
    for d in mine:
        d.mkdir(exist_ok=True)
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    assert [d.exists() for d in mine] == [False, False]


@pytest.mark.skipif(os.name == "nt", reason="RLIMIT_FSIZE, which stands in for a full disk here, is POSIX-only")
@pytest.mark.parametrize("limited", [True, False])
def test_a_forced_import_that_fails_midway_puts_the_earlier_library_back(tmp_path: Path, limited: bool) -> None:
    import resource

    zpath, _sid = _export(tmp_path, seconds=10)  # an 880 KB WAV
    out = tmp_path / "out"
    old = _old_library(out)
    before = _tree(out)
    # The limit sits halfway between the largest database and the WAV, so it follows schema growth.
    sizes = {i.filename: i.file_size for i in zipfile.ZipFile(zpath).infolist()}
    wav = max(n for name, n in sizes.items() if name.startswith("audio/"))
    largest_db = max(n for name, n in sizes.items() if not name.startswith("audio/"))
    assert largest_db < wav, f"the bundle's largest database ({largest_db} B) no longer fits under its WAV ({wav} B)"

    def _small_files() -> None:
        # Python ignores SIGXFSZ, so a write past the limit raises OSError(EFBIG) the
        # way a full disk raises ENOSPC: after validation, partway through extraction.
        # Validation's copy of state.db and its extraction fit; the WAV does not.
        resource.setrlimit(resource.RLIMIT_FSIZE, ((largest_db + wav) // 2, resource.RLIM_INFINITY))

    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out), "--force"],
        capture_output=True,
        text=True,
        check=False,
        preexec_fn=_small_files if limited else None,
    )
    if limited:
        assert got.returncode != 0 and "earlier library was put back" in got.stderr, got.stderr
        assert _tree(out) == before  # nothing the failed import wrote, every byte of the old one
        assert sorted(p.name for p in out.iterdir()) == sorted({f.relative_to(out).parts[0] for f in old})
    else:
        # Control: the same import with room to write replaces the old library and drops the aside.
        assert got.returncode == 0, got.stderr
        assert not any(f.exists() and f.read_bytes() == b for f, b in old.items())
        assert not list(out.glob(".fixture-import.replaced-*"))


@pytest.mark.parametrize("leftover", [True, False])
def test_an_import_refuses_a_dir_holding_a_library_an_interrupted_force_import_replaced(
    tmp_path: Path, leftover: bool
) -> None:
    zpath, _sid = _export(tmp_path)
    out = tmp_path / "out"
    aside = out / ".fixture-import.replaced-4242"
    if leftover:  # what a --force import killed between its rename aside and its put back leaves
        _old_library(aside)
    else:
        out.mkdir()
    before = _tree(out)
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out), "--force"],
        capture_output=True,
        text=True,
        check=False,
    )
    if leftover:
        assert got.returncode == 2 and str(aside) in got.stderr and "interrupted --force import" in got.stderr, (
            got.stderr
        )
        assert _tree(out) == before  # neither written over nor deleted: only a person can choose
    else:
        assert got.returncode == 0, got.stderr  # control: the same dir without it imports


@pytest.mark.parametrize("kind", ["file", "dir", "link"])
def test_ensure_replaces_only_a_current_that_is_a_link_and_fails_loud_otherwise(tmp_path: Path, kind: str) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000301")
    cache = tmp_path / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    current = cache / "current"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    if kind == "file":
        current.write_text("someone else's")
    elif kind == "dir":
        current.mkdir()
        (current / "keep").write_text("x")
    else:
        current.symlink_to(elsewhere, target_is_directory=True)
    out = tmp_path / "out"
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    if kind == "link":
        assert got.returncode == 0, got.stderr  # control: a link is the script's own, and moves
        assert current.is_symlink() and current.resolve() == out.resolve()
        assert elsewhere.is_dir()  # the old target is never touched
        assert (cache / "current.txt").read_text().strip() == str(out.resolve())
    else:
        assert got.returncode == 2 and "is not a link" in got.stderr, got.stderr
        assert not current.is_symlink()
        if kind == "file":
            assert current.read_text() == "someone else's"
        else:
            assert (current / "keep").read_text() == "x"


@pytest.mark.parametrize("links", [False, True])
def test_ensure_succeeds_where_links_need_a_privilege_and_leaves_no_stale_link(tmp_path: Path, links: bool) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000302")
    cache = tmp_path / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (cache / "current").symlink_to(elsewhere, target_is_directory=True)  # an earlier run's link
    out = tmp_path / "out"
    # A double for the OS only: Path.symlink_to fails as it does on Windows without
    # Developer Mode (ERROR_PRIVILEGE_NOT_HELD); pack.py itself runs unchanged.
    deny = (
        ""
        if links
        else (
            "def _deny(*a, **k): raise OSError(1314, 'A required privilege is not held by the client')\n"
            "pathlib.Path.symlink_to = _deny\n"
        )
    )
    code = (
        f"import pathlib, runpy, sys\n{deny}sys.argv = [sys.argv[0], 'ensure', '--data-dir', sys.argv[1]]\n"
        f"runpy.run_path({str(PACK)!r}, run_name='__main__')\n"
    )
    got = subprocess.run(
        [sys.executable, "-c", code, str(out)], capture_output=True, text=True, env=_env(tmp_path), check=False
    )
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == str(out.resolve())
    assert (cache / "current.txt").read_text().strip() == str(out.resolve())  # the portable pointer, always
    if links:
        assert (cache / "current").resolve() == out.resolve()  # control: where links work, current follows
    else:
        assert not os.path.lexists(cache / "current"), "the earlier link would name another pack's dir"
        assert "could not be made a link" in got.stderr, got.stderr
    assert elsewhere.is_dir()


@pytest.mark.parametrize("failing_rename", [1, 2])
def test_a_forced_import_whose_move_aside_fails_leaves_the_earlier_library_in_place(
    tmp_path: Path, failing_rename: int
) -> None:
    zpath, _sid = _export(tmp_path)
    out = tmp_path / "out"
    _old_library(out)
    before = _tree(out)
    # A double for the OS only: the Nth Path.rename fails as a locked or protected
    # root makes it fail; fixture.py itself runs unchanged.
    code = (
        "import pathlib, runpy, sys\n"
        "real = pathlib.Path.rename\n"
        "calls = [0]\n"
        "def rename(self, target):\n"
        "    calls[0] += 1\n"
        f"    if calls[0] == {failing_rename}:\n"
        "        raise PermissionError(13, 'Permission denied', str(self))\n"
        "    return real(self, target)\n"
        "pathlib.Path.rename = rename\n"
        "sys.argv = [sys.argv[1], 'import', '--zip', sys.argv[2], '--data-dir', sys.argv[3], '--force']\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n"
    )
    got = subprocess.run(
        [sys.executable, "-c", code, str(FIXTURE), str(zpath), str(out)], capture_output=True, text=True, check=False
    )
    assert got.returncode != 0 and "earlier library was put back" in got.stderr, got.stderr
    assert _tree(out) == before  # every root back where it was, none cleared, nothing new
    assert not list(out.glob(".fixture-import.replaced-*"))
    # Control: the same import with renames that work replaces the library.
    ok = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(out), "--force"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr
    assert _tree(out) != before


@pytest.mark.skipif(os.name == "nt", reason="directory symlinks need a privilege on Windows")
@pytest.mark.parametrize("with_stems", [True, False])
def test_export_follows_a_stems_root_linked_to_another_disk_once(tmp_path: Path, with_stems: bool) -> None:
    data, sid = _library(tmp_path)
    stems = data / "state" / "stems"
    if stems.is_dir() and not stems.is_symlink():
        shutil.rmtree(stems)
    external = tmp_path / "external-disk" / "stems"
    (external / sid).mkdir(parents=True)
    (external / sid / "vocals.wav").write_bytes(b"vocals")
    (external / sid / "loop").symlink_to(external, target_is_directory=True)  # a link back up the tree
    stems.symlink_to(external, target_is_directory=True)
    zpath = tmp_path / "x.zip"
    args = ["export", "--data-dir", str(data), "--ids", sid, "--out", str(zpath), "--allow-unanalyzed"]
    got = subprocess.run(
        [sys.executable, str(FIXTURE), *args, *(["--with-stems"] if with_stems else [])],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert got.returncode == 0, got.stderr
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        stem_names = [n for n in names if n.startswith("state/stems/")]
        if with_stems:
            assert stem_names == [f"state/stems/{sid}/vocals.wav"], stem_names  # once, not via the loop
            assert z.read(stem_names[0]) == b"vocals"
        else:
            assert stem_names == []  # control: stems stay out unless asked for
