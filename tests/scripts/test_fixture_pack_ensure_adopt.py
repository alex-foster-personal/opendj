"""Ensure and adopt: happy path, locks, corruption, rekordbox ANLZ.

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


def test_adopt_then_ensure_unpacks_playable_library(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)

    empty = _run(tmp_path, "ensure")
    assert empty.returncode == 3, empty.stderr

    adopt = _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000001", "--allow-unanalyzed")
    assert adopt.returncode == 0, adopt.stderr
    meta = json.loads((tmp_path / "shared" / "fixture-pack-20261013-000001" / "pack.json").read_text())
    assert meta["stable_ids"] == [sid]

    got = _run(tmp_path, "ensure", "--print-env")
    assert got.returncode == 0, got.stderr
    env = dict(line.split("=", 1) for line in got.stdout.splitlines())
    assert env["ODJ_FIXTURE_IDS"] == sid
    out = Path(env["ODJ_FIXTURE_DATA_DIR"])
    con = sqlite3.connect(out / "state" / "state.db")
    (path,) = con.execute("SELECT file_path FROM tracks WHERE stable_id=?", (sid,)).fetchone()
    con.close()
    assert Path(path).is_file() and Path(path).is_relative_to(out)
    assert Path(path).read_bytes() == (tmp_path / "lib" / "music" / "a.wav").read_bytes()
    with wave.open(path, "rb") as w:
        assert (w.getframerate(), w.getnframes()) == (44100, 44100)


def test_ensure_refuses_a_corrupt_zip(tmp_path: Path) -> None:
    zpath, _sid = _export(tmp_path)
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000002", "--allow-unanalyzed"
        ).returncode
        == 0
    )
    shared_zip = tmp_path / "shared" / "fixture-pack-20261013-000002" / "odj-fixture.zip"
    raw = bytearray(shared_zip.read_bytes())
    raw[len(raw) // 2] ^= 0xFF  # whole, but wrong
    shared_zip.write_bytes(bytes(raw))

    got = _run(tmp_path, "ensure")
    assert got.returncode == 4, got.stderr
    assert "sha256 mismatch" in got.stderr
    assert not (tmp_path / "cache" / "fixture-pack-20261013-000002" / "data").exists()
    # The corrupt copy is gone from the shared cache too, so a rerun cannot loop on it.
    assert not (tmp_path / "shared" / "fixture-pack-20261013-000002" / "odj-fixture.zip").exists()
    assert _run(tmp_path, "ensure").returncode == 3


def test_ensure_takes_over_a_stale_lock_and_releases_it(tmp_path: Path) -> None:
    zpath, _sid = _export(tmp_path)
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000003", "--allow-unanalyzed"
        ).returncode
        == 0
    )
    lock = tmp_path / "cache" / ".ensure.lock"
    lock.mkdir(parents=True)
    os.utime(lock, (0, 0))

    got = _run(tmp_path, "ensure")
    assert got.returncode == 0, got.stderr
    assert "stale lock" in got.stderr
    assert not lock.exists()


def test_ensure_refuses_to_overwrite_a_library_it_did_not_write(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000004")
    live = tmp_path / "lib" / "data"
    before = (live / "state" / "state.db").read_bytes()

    got = _run(tmp_path, "ensure", "--data-dir", str(live))
    assert got.returncode == 2, got.stderr
    assert "refusing to overwrite" in got.stderr
    assert (live / "state" / "state.db").read_bytes() == before
    # Control: an empty dir is fine, and so is a re-run into a dir a pack filled.
    fresh = tmp_path / "fresh"
    assert _run(tmp_path, "ensure", "--data-dir", str(fresh)).returncode == 0
    assert _run(tmp_path, "ensure", "--data-dir", str(fresh)).returncode == 0


def test_ensure_never_runs_a_tampered_importer(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000005"
    _adopted(tmp_path, tag)
    canary = tmp_path / "ran"
    (tmp_path / "shared" / tag / "fixture.py").write_text(f"open({str(canary)!r}, 'w').close()\n")

    got = _run(tmp_path, "ensure")
    assert got.returncode == 4, got.stderr
    assert not canary.exists()
    assert not (tmp_path / "shared" / tag / "fixture.py").exists()
    # The rerun must not fall back to some other, unverified importer.
    rerun = _run(tmp_path, "ensure")
    assert rerun.returncode == 3, rerun.stderr
    assert not canary.exists()


def test_an_interrupted_import_is_resumed_not_refused(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000006")
    out = tmp_path / "out"
    (out / "state").mkdir(parents=True)
    (out / "state" / "state.db").write_bytes(b"half written")
    (out / ".fixture-pack.importing").write_text("fixture-pack-20261013-000006")

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert (out / ".fixture-pack.json").is_file()
    assert not (out / ".fixture-pack.importing").exists()


def test_export_refuses_a_picked_track_with_no_analysis(tmp_path: Path) -> None:
    data, sid = _library(tmp_path)
    zpath = tmp_path / "x.zip"
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "export", "--data-dir", str(data), "--ids", sid, "--out", str(zpath)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 2, got.stderr
    assert "no rekordbox ANLZ files" in got.stderr
    assert not zpath.exists()


def test_a_newer_pack_replaces_the_files_of_the_one_before(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000007")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    stale = [
        out / "state" / "stems" / "old" / "vocals.wav",
        out / "audio" / "old.wav",
        out / "pioneer-share" / "PIONEER" / "USBANLZ" / "old" / "ANLZ0000.2EX",
    ]
    for f in stale:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"from the earlier pack")
    newer, sid = _export(tmp_path / "b")
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(newer), "--tag", "fixture-pack-20261013-000008", "--allow-unanalyzed"
        ).returncode
        == 0
    )

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert [f for f in stale if f.exists()] == []
    assert json.loads((out / ".fixture-pack.json").read_text())["stable_ids"] == [sid]
    assert [p.name for p in (out / "audio").iterdir()] == [f"{sid}.wav"]


def test_force_replacement_clears_the_old_library_files(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000009")
    live = tmp_path / "lib" / "data"
    stale = live / "state" / "stems" / "old" / "vocals.wav"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"not in the pack")

    got = _run(tmp_path, "ensure", "--data-dir", str(live), "--force")
    assert got.returncode == 0, got.stderr
    assert not stale.exists()
    assert (live / ".fixture-pack.json").is_file()


def test_a_truncated_completion_marker_means_import_again(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000010")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    (out / ".fixture-pack.json").write_text('{"sha2')

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert json.loads((out / ".fixture-pack.json").read_text())["sha256"]


def test_pack_carries_the_raw_anlz_files_the_backend_reads(tmp_path: Path) -> None:
    data, sid, dat = _rekordbox_mapped(tmp_path)
    zpath = tmp_path / "x.zip"
    # Export maps /PIONEER/ with the app's resolver; remote mode points it at this share.
    src_env = {**os.environ, "MDT_LIBRARY_MODE": "remote", "MDT_CRATE_ROOT": str(dat.parents[5])}
    # The app's own ANLZ endpoint code writes the source library's anlz-cache entry,
    # keyed on the ANLZ files' mtime; the pack must carry it and keep it a hit.
    warm = (
        "import sys\n"
        "from apps.adapters.rekordbox.paths import resolve_content\n"
        "from apps.webui.server.rb_vendor_pkg.anlz import build_anlz_payload\n"
        "build_anlz_payload(resolve_content(sys.argv[1]), 200)\n"
    )
    made = subprocess.run(
        [sys.executable, "-c", warm, sid],
        cwd=ROOT,
        env={**src_env, "MDT_DATA_DIR": str(data)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert made.returncode == 0, made.stderr
    cache_src = data / "state" / "anlz-cache" / f"{sid}.json"
    assert cache_src.is_file(), "the production payload builder wrote no anlz-cache entry"
    subprocess.run(
        [sys.executable, str(FIXTURE), "export", "--data-dir", str(data), "--pick", "1", "--out", str(zpath)],
        check=True,
        env=src_env,
    )
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000011").returncode == 0
    got = _run(tmp_path, "ensure", "--print-env")
    assert got.returncode == 0, got.stderr
    env = {k: shlex.split(v)[0] for k, v in (line.split("=", 1) for line in got.stdout.splitlines())}

    # The production lookup, in the environment ensure hands out, finds the unpacked files.
    probe = (
        "import json, sys\n"
        "from apps.adapters.rekordbox.paths import anlz_dir, resolve_content\n"
        "from apps.webui.server.rb_vendor_pkg.anlz import build_anlz_payload\n"
        "c = resolve_content(sys.argv[1])\n"
        "d = anlz_dir(c)\n"
        "from apps.webui.server.rb_vendor_pkg.anlz_cache import _anlz_mtime, _load_cached_payload\n"
        "hit = _load_cached_payload(c.stable_id, _anlz_mtime(d), 200) is not None\n"  # before build can rewrite it
        "payload = build_anlz_payload(c, 200)\n"
        "print(json.dumps({p.name: p.stat().st_mtime for p in sorted(d.iterdir())}"
        " | {'dir': str(d), 'beats': payload['beatgrid'], 'cache_hit': hit}))\n"
    )
    serve_env = {**os.environ, **{k: v for k, v in env.items() if k.startswith("MDT_")}}
    out = subprocess.run(
        [sys.executable, "-c", probe, sid], cwd=ROOT, env=serve_env, capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    found = json.loads(out.stdout.splitlines()[-1])
    # The production parser read the bundled grid, not an empty or local fallback.
    # The unpacked anlz-cache entry is the source's, byte for byte, and still a hit.
    assert found.pop("cache_hit") is True
    unpacked = Path(env["ODJ_FIXTURE_DATA_DIR"]) / "state" / "anlz-cache" / f"{sid}.json"
    assert unpacked.read_bytes() == cache_src.read_bytes()
    beats = found.pop("beats")
    assert (beats["source"], beats["beat_count"]) == ("rekordbox", 8), beats
    assert [(b["n"], b["t"]) for b in beats["beats"][:2]] == [(1, 0.5), (2, 1.0)]
    assert Path(found.pop("dir")).is_relative_to(Path(env["ODJ_FIXTURE_DATA_DIR"]).resolve())
    assert found == {f.name: f.stat().st_mtime for f in sorted(dat.parent.iterdir())}


def test_an_unanalyzed_pick_finds_nothing_to_pack(tmp_path: Path) -> None:
    # Control for the test above: the same library without the ANLZ files has no candidate.
    data, _, dat = _rekordbox_mapped(tmp_path)
    for f in dat.parent.iterdir():
        f.unlink()
    src_env = {**os.environ, "MDT_LIBRARY_MODE": "remote", "MDT_CRATE_ROOT": str(dat.parents[5])}
    got = subprocess.run(
        [
            sys.executable,
            str(FIXTURE),
            "export",
            "--data-dir",
            str(data),
            "--pick",
            "1",
            "--out",
            str(tmp_path / "x.zip"),
        ],
        env=src_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 2, got.stderr
    assert "no track has both audio and rekordbox ANLZ files" in got.stderr


def test_print_env_is_safe_to_eval_for_any_path(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000012")
    out = tmp_path / "a dir; touch pwned"
    got = _run(tmp_path, "ensure", "--data-dir", str(out), "--print-env")
    assert got.returncode == 0, got.stderr
    # Each line must be exactly one shell word after the "=", whatever the shell.
    lines = dict(line.split("=", 1) for line in got.stdout.splitlines())
    assert shlex.split(lines["ODJ_FIXTURE_DATA_DIR"]) == [str(out)]
    sh = shutil.which("bash") or shutil.which("sh")
    if sh is None:
        pytest.skip("eval of --print-env output needs a POSIX shell, which this platform lacks")
    assert sh is not None  # skip() raises; this narrows the type for checkers that cannot see pytest
    shown = subprocess.run(
        [sh, "-c", 'eval "$1"; printf %s "$ODJ_FIXTURE_DATA_DIR"', "_", got.stdout],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert shown.stdout == str(out), shown
    assert not (tmp_path / "pwned").exists()


def test_a_truncated_pack_json_is_not_a_pack(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000013"
    _adopted(tmp_path, tag)
    good = (tmp_path / "shared" / tag / "pack.json").read_text()
    (tmp_path / "shared" / tag / "pack.json").write_text(good[:20])
    assert _run(tmp_path, "ensure").returncode == 3
    # Once whole again it is found, and a truncated copy in the session cache is replaced.
    (tmp_path / "shared" / tag / "pack.json").write_text(good)
    (tmp_path / "cache" / tag).mkdir(parents=True)
    (tmp_path / "cache" / tag / "pack.json").write_text(good[:20])
    got = _run(tmp_path, "ensure")
    assert got.returncode == 0, got.stderr
    assert (tmp_path / "cache" / tag / "pack.json").read_text() == good


def test_adopt_refuses_a_zip_whose_tracks_lack_analysis(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)
    got = _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000014")
    assert got.returncode == 2, got.stderr
    assert "carry no rekordbox ANLZ files" in got.stderr and sid in got.stderr
    assert not (tmp_path / "shared" / "fixture-pack-20261013-000014").exists()
    # Control: the explicit override adopts it and pack.json says which tracks are bare.
    assert (
        _run(
            tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000014", "--allow-unanalyzed"
        ).returncode
        == 0
    )
    meta = json.loads((tmp_path / "shared" / "fixture-pack-20261013-000014" / "pack.json").read_text())
    assert meta["unanalyzed"] == [sid]


def test_an_analyzed_zip_adopts_without_override(tmp_path: Path) -> None:
    data, _, dat = _rekordbox_mapped(tmp_path)
    zpath = tmp_path / "x.zip"
    src_env = {**os.environ, "MDT_LIBRARY_MODE": "remote", "MDT_CRATE_ROOT": str(dat.parents[5])}
    subprocess.run(
        [sys.executable, str(FIXTURE), "export", "--data-dir", str(data), "--pick", "1", "--out", str(zpath)],
        check=True,
        env=src_env,
    )
    got = _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000015")
    assert got.returncode == 0, got.stderr
    assert (
        json.loads((tmp_path / "shared" / "fixture-pack-20261013-000015" / "pack.json").read_text())["unanalyzed"] == []
    )


def test_a_corrected_importer_triggers_a_reimport(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000016")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    canary = out / "state" / "left-by-old-import"
    canary.write_text("x")
    # Same zip, new tag, different (still valid) importer: the done marker must not match.
    tag = "fixture-pack-20261013-000017"
    (tmp_path / "shared" / tag).mkdir(parents=True)
    old = tmp_path / "shared" / "fixture-pack-20261013-000016"
    shutil.copyfile(old / "odj-fixture.zip", tmp_path / "shared" / tag / "odj-fixture.zip")
    for sibling in old.glob("fixture*.py"):
        shutil.copyfile(sibling, tmp_path / "shared" / tag / sibling.name)
    importer = tmp_path / "shared" / tag / "fixture.py"
    importer.write_text((old / "fixture.py").read_text() + "\n# corrected\n")
    meta = json.loads((old / "pack.json").read_text())
    meta |= {"tag": tag, "importer_sha256": hashlib.sha256(importer.read_bytes()).hexdigest()}
    (tmp_path / "shared" / tag / "pack.json").write_text(json.dumps(meta))

    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0, got.stderr
    assert not canary.exists()
    assert json.loads((out / ".fixture-pack.json").read_text())["tag"] == tag


def test_adopt_refuses_a_manifest_version_the_importer_cannot_read(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    bumped = tmp_path / "v999.zip"
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(bumped, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "manifest.json":
                data = json.dumps(json.loads(data) | {"version": 999}).encode()
            dst.writestr(item, data)
    got = _run(tmp_path, "adopt", "--zip", str(bumped), "--tag", "fixture-pack-20261013-000018", "--allow-unanalyzed")
    assert got.returncode == 2, got.stderr
    assert "manifest version 999" in got.stderr
    assert _run(tmp_path, "ensure").returncode == 3  # nothing was registered


def test_a_contender_mid_takeover_keeps_others_off_the_lock(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000019")
    lock = tmp_path / "cache" / ".ensure.lock"
    guard = tmp_path / "cache" / ".ensure.lock.takeover"
    lock.mkdir(parents=True)
    (lock / "owner").write_text("someone-else")
    os.utime(lock, (0, 0))
    guard.mkdir()  # fresh: another process is taking the stale lock over right now
    env = {
        **os.environ,
        "ODJ_FIXTURE_SHARED": str(tmp_path / "shared"),
        "ODJ_FIXTURE_CACHE": str(tmp_path / "cache"),
        "ODJ_FIXTURE_REPO": "invalid/./repo",
        "GH_TOKEN": "",
    }
    proc = subprocess.Popen(
        [sys.executable, str(PACK), "ensure"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=4)
        assert (lock / "owner").read_text() == "someone-else"  # left for the guard holder
    finally:
        proc.kill()
        proc.wait()
    # Once the guard goes stale (its holder died), the stale lock is taken over.
    os.utime(guard, (0, 0))
    got = _run(tmp_path, "ensure")
    assert got.returncode == 0, got.stderr
    assert not lock.exists() and not guard.exists()


def test_import_refuses_manifest_paths_outside_the_bundle(tmp_path: Path) -> None:
    zpath, _sid = _export(tmp_path)
    victim = tmp_path / "victim.txt"
    victim.write_text("x")
    os.utime(victim, (1000, 1000))
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(bad, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "manifest.json":
                m = json.loads(data)
                m["anlz_files"] = {str(victim): 5.0, "../../victim.txt": 5.0}
                data = json.dumps(m).encode()
            dst.writestr(item, data)
    out = tmp_path / "out"
    got = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(bad), "--data-dir", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 2, got.stderr
    assert "not bundled members" in got.stderr
    assert victim.stat().st_mtime == 1000
    # Control: the untouched zip imports.
    assert (
        subprocess.run(
            [sys.executable, str(FIXTURE), "import", "--zip", str(zpath), "--data-dir", str(tmp_path / "ok")],
            check=False,
        ).returncode
        == 0
    )
