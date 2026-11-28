"""Export, adopt validation, manifest tampering, and session pack.json guards.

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


def test_export_refuses_an_empty_id_list(tmp_path: Path) -> None:
    data, _ = _library(tmp_path)
    got = subprocess.run(
        [
            sys.executable,
            str(FIXTURE),
            "export",
            "--data-dir",
            str(data),
            "--ids",
            ",",
            "--out",
            str(tmp_path / "x.zip"),
            "--allow-unanalyzed",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert got.returncode == 2, got.stderr
    assert "names no track" in got.stderr
    assert not (tmp_path / "x.zip").exists()


def test_a_damaged_session_pack_json_never_deletes_the_shared_pack(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000020"
    _adopted(tmp_path, tag)
    assert _run(tmp_path, "ensure").returncode == 0
    shared = tmp_path / "shared" / tag
    before = {n: (shared / n).read_bytes() for n in ("odj-fixture.zip", "fixture.py", "pack.json")}
    local = tmp_path / "cache" / tag / "pack.json"
    meta = json.loads(local.read_text())
    local.write_text(json.dumps(meta | {"sha256": "0" * 64, "importer_sha256": "1" * 64}))

    got = _run(tmp_path, "ensure")
    assert got.returncode == 4, got.stderr
    assert {n: (shared / n).read_bytes() for n in before} == before
    # The rerun recopies the whole pack from the project tier and imports it.
    again = _run(tmp_path, "ensure")
    assert again.returncode == 0, again.stderr


def test_an_anlz_claim_must_name_a_bundled_raw_anlz_file(tmp_path: Path) -> None:
    zpath, _ = _analyzed_zip(tmp_path)

    def claim_state_db(m: dict) -> dict:
        for row in m["tracks"].values():
            row["anlz"] = ["state/state.db"]  # a member, but not an ANLZ file
        return m

    bad = _rewritten(zpath, tmp_path / "bad.zip", claim_state_db)
    got = _run(tmp_path, "adopt", "--zip", str(bad), "--tag", "fixture-pack-20261013-000021")
    assert got.returncode == 2, got.stderr
    assert "carry no rekordbox ANLZ files" in got.stderr
    # Control: the same export with its real claims adopts.
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000022").returncode == 0


def test_adopt_refuses_a_pack_with_no_tracks(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    empty = _rewritten(zpath, tmp_path / "empty.zip", lambda m: m | {"tracks": {}})
    got = _run(tmp_path, "adopt", "--zip", str(empty), "--tag", "fixture-pack-20261013-000023", "--allow-unanalyzed")
    assert got.returncode == 2, got.stderr
    assert "bundles no tracks" in got.stderr
    assert _run(tmp_path, "ensure").returncode == 3  # nothing was registered


def test_a_forced_direct_import_clears_the_earlier_library(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    left = [
        out / "state" / "stems" / "old.flac",
        out / "audio" / "old.wav",
        out / "pioneer-share" / "old" / "ANLZ0000.2EX",
    ]
    for f in left:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    # A bundle that fails validation must not wipe anything first.
    unsafe = _rewritten(zpath, tmp_path / "unsafe.zip", lambda m: m, {"../escape.txt": b"x"})
    got = subprocess.run(
        [*imp, str(unsafe), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
    )
    assert got.returncode == 2 and "unsafe path" in got.stderr, got.stderr
    assert all(f.exists() for f in left)
    assert not (tmp_path / "escape.txt").exists()

    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out), "--force"], check=False).returncode == 0
    assert not any(f.exists() for f in left)
    assert (out / "state" / "state.db").exists()


def test_a_manifest_id_the_bundled_library_lacks_is_refused(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)
    ghost = _rewritten(zpath, tmp_path / "ghost.zip", lambda m: m | {"tracks": {"ghost-id": m["tracks"][sid]}})
    got = _run(tmp_path, "adopt", "--zip", str(ghost), "--tag", "fixture-pack-20261013-000024", "--allow-unanalyzed")
    assert got.returncode == 2, got.stderr
    assert "tracks row for ['ghost-id']" in got.stderr
    assert _run(tmp_path, "ensure").returncode == 3  # nothing was registered
    # The importer agrees on its own: audio no tracks row points at is a failed import.
    imp = subprocess.run(
        [sys.executable, str(FIXTURE), "import", "--zip", str(ghost), "--data-dir", str(tmp_path / "o")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert imp.returncode == 2 and "tracks row for ['ghost-id']" in imp.stderr, imp.stderr


def test_adopt_refuses_a_tag_ensure_could_never_find(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    got = _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "my-pack", "--allow-unanalyzed")
    assert got.returncode == 2, got.stderr
    assert "must be fixture-pack-YYYYMMDD-HHMMSS" in got.stderr
    assert not (tmp_path / "shared" / "my-pack").exists()


def test_ensure_reimports_when_a_hydrated_file_went_missing(tmp_path: Path) -> None:
    _adopted(tmp_path, "fixture-pack-20261013-000025")
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    # Control: an intact hydration takes the fast path.
    again = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert again.returncode == 0 and "importing it again" not in again.stderr, again.stderr
    audio = next((out / "audio").iterdir())
    for victim in (audio, out / "state" / "state.db"):
        victim.unlink()
        got = _run(tmp_path, "ensure", "--data-dir", str(out))
        assert got.returncode == 0, got.stderr
        assert "importing it again" in got.stderr
        assert victim.is_file()
    audio.write_bytes(b"truncated")
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert "importing it again" in got.stderr and audio.stat().st_size > 9, got.stderr
    # Different bytes of the same length are an alteration too.
    original = audio.read_bytes()
    audio.write_bytes(original[:-1] + bytes([original[-1] ^ 0xFF]))
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert "importing it again" in got.stderr and audio.read_bytes() == original, got.stderr


def test_only_timestamp_tags_are_accepted_or_resolved(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    got = _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-z", "--allow-unanalyzed")
    assert got.returncode == 2 and "must be fixture-pack-" in got.stderr, got.stderr
    assert not (tmp_path / "shared" / "fixture-pack-z").exists()
    # A complete pack left under such a name by an older script never outranks a timestamped one.
    tag = "fixture-pack-20261013-000026"
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    shutil.copytree(tmp_path / "shared" / tag, tmp_path / "shared" / "fixture-pack-z")
    got = _run(tmp_path, "ensure", "--print-env")
    assert got.returncode == 0, got.stderr
    assert f"ODJ_FIXTURE_TAG={tag}" in got.stdout


def test_adopt_refuses_a_manifest_naming_audio_the_zip_lacks(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)

    def lose_audio(m: dict) -> dict:
        m["tracks"][sid]["bundle_path"] = "audio/missing.wav"
        return m

    got = _run(
        tmp_path,
        "adopt",
        "--zip",
        str(_rewritten(zpath, tmp_path / "lost.zip", lose_audio)),
        "--tag",
        "fixture-pack-20261013-000027",
        "--allow-unanalyzed",
    )
    assert got.returncode == 2, got.stderr
    assert f"audio for ['{sid}'] is not in the zip" in got.stderr
    assert _run(tmp_path, "ensure").returncode == 3


def test_ensure_reimports_when_the_master_db_went_missing(tmp_path: Path) -> None:
    zpath, _ = _analyzed_zip(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000028").returncode == 0
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    (out / "master.plain.db").unlink()
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 0 and "importing it again" in got.stderr, got.stderr
    assert (out / "master.plain.db").is_file()


def test_impossible_or_future_tags_are_refused_and_never_resolved(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    for bad in ("fixture-pack-20261399-999999", "fixture-pack-20991231-000000"):
        got = _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", bad, "--allow-unanalyzed")
        assert got.returncode == 2 and "must be fixture-pack-" in got.stderr, (bad, got.stderr)
    tag = "fixture-pack-20261013-000029"
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0
    for planted in ("fixture-pack-20261399-999999", "fixture-pack-20991231-000000"):
        shutil.copytree(tmp_path / "shared" / tag, tmp_path / "shared" / planted)
    got = _run(tmp_path, "ensure", "--print-env")
    assert got.returncode == 0 and f"ODJ_FIXTURE_TAG={tag}" in got.stdout, got.stdout + got.stderr


def test_analysis_must_be_reachable_through_the_bundled_rekordbox_db(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    cases = {
        "declared but missing": _rewritten(zpath, tmp_path / "a.zip", lambda m: m, drop=("master.plain.db",)),
        "dropped and undeclared": _rewritten(
            zpath, tmp_path / "b.zip", lambda m: m | {"has_master_plain_db": False}, drop=("master.plain.db",)
        ),
        "pointing elsewhere": _with_master_db(
            zpath,
            tmp_path / "c.zip",
            "UPDATE djmdContent SET AnalysisDataPath='/PIONEER/USBANLZ/zz/other/ANLZ0000.DAT'",
        ),
    }
    for i, (why, bad) in enumerate(cases.items()):
        got = _run(tmp_path, "adopt", "--zip", str(bad), "--tag", f"fixture-pack-20261013-00003{i}")
        assert got.returncode == 2, (why, got.stderr)
        assert "master.plain.db" in got.stderr, (why, got.stderr)
    # Declaring a database the zip lacks breaks the importer, so no override admits it.
    got = _run(
        tmp_path,
        "adopt",
        "--zip",
        str(cases["declared but missing"]),
        "--tag",
        "fixture-pack-20261013-000038",
        "--allow-unanalyzed",
    )
    assert got.returncode == 2 and "declares master.plain.db" in got.stderr, got.stderr
    # Control: the untouched export adopts.
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000039").returncode == 0


def test_a_forced_import_of_a_bundle_without_its_library_wipes_nothing(tmp_path: Path) -> None:
    zpath, _ = _export(tmp_path)
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    for bad in (
        _rewritten(zpath, tmp_path / "nodb.zip", lambda m: m, drop=("state/state.db",)),
        _rewritten(
            zpath,
            tmp_path / "junk.zip",
            lambda m: m,
            drop=("state/state.db",),
            extra={"state/state.db": b"not a database"},
        ),
    ):
        got = subprocess.run(
            [*imp, str(bad), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
        )
        assert got.returncode == 2 and "state" in got.stderr, got.stderr
        assert keep.exists() and (out / "state" / "state.db").exists()


def test_adopt_refuses_any_bundle_its_importer_would_refuse(tmp_path: Path) -> None:
    zpath, _sid = _analyzed_zip(tmp_path)
    bad = {
        "a declared state file the zip lacks": _rewritten(
            zpath, tmp_path / "s.zip", lambda m: m | {"state_files": [*m["state_files"], "state/ghost.json"]}
        ),
        "a non-numeric ANLZ mtime": _rewritten(
            zpath, tmp_path / "t.zip", lambda m: m | {"anlz_files": {k: "x" for k in m["anlz_files"]}}
        ),
        "an ANLZ mtime os.utime overflows on": _rewritten(
            zpath, tmp_path / "o.zip", lambda m: m | {"anlz_files": {k: 1e300 for k in m["anlz_files"]}}
        ),
        "an ANLZ mtime ext4 silently clamps": _rewritten(
            zpath, tmp_path / "c.zip", lambda m: m | {"anlz_files": {k: 15032385536 for k in m["anlz_files"]}}
        ),
        "a negative ANLZ mtime Windows refuses": _rewritten(
            zpath, tmp_path / "n.zip", lambda m: m | {"anlz_files": {k: -1 for k in m["anlz_files"]}}
        ),
        "a tombstoned track": _with_master_db(
            zpath, tmp_path / "d.zip", "UPDATE tracks SET deleted_at='2026-10-13T00:00:00Z'", member="state/state.db"
        ),
    }
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    for i, (why, z) in enumerate(bad.items()):
        got = _run(tmp_path, "adopt", "--zip", str(z), "--tag", f"fixture-pack-20261013-00004{i}")
        assert got.returncode == 2, (why, got.stderr)
        # The direct importer refuses it too, before --force removes anything.
        imp_got = subprocess.run(
            [*imp, str(z), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
        )
        assert imp_got.returncode == 2, (why, imp_got.stderr)
        assert keep.exists(), why
    assert _run(tmp_path, "ensure").returncode == 3  # nothing was registered
    # Control: the untouched bundle passes the importer's check and adopts.
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(zpath)], check=False).returncode == 0
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", "fixture-pack-20261013-000049").returncode == 0


def test_a_damaged_member_is_refused_before_anything_is_removed(tmp_path: Path) -> None:
    zpath, _sid = _export(tmp_path)
    damaged = tmp_path / "damaged.zip"
    shutil.copyfile(zpath, damaged)
    with zipfile.ZipFile(damaged) as z:
        info = next(i for i in z.infolist() if i.filename.startswith("audio/"))
    raw = bytearray(damaged.read_bytes())
    # Local header is 30 bytes plus name and extra; the export stores members uncompressed.
    start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    raw[start + info.compress_size // 2] ^= 0xFF
    damaged.write_bytes(bytes(raw))
    got = _run(tmp_path, "adopt", "--zip", str(damaged), "--tag", "fixture-pack-20261013-000050", "--allow-unanalyzed")
    assert got.returncode == 2 and "damaged" in got.stderr, got.stderr
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    got2 = subprocess.run(
        [*imp, str(damaged), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
    )
    assert got2.returncode == 2 and "damaged" in got2.stderr, got2.stderr
    assert keep.exists()
    # Control: the undamaged copy passes check.
    assert subprocess.run([sys.executable, str(FIXTURE), "check", "--zip", str(zpath)], check=False).returncode == 0


def test_a_damaged_cached_zip_is_dropped_and_refetched_not_crashed_on(tmp_path: Path) -> None:
    tag = "fixture-pack-20261013-000051"
    _adopted(tmp_path, tag)
    out = tmp_path / "out"
    assert _run(tmp_path, "ensure", "--data-dir", str(out)).returncode == 0
    cached = tmp_path / "cache" / tag / "odj-fixture.zip"
    cached.write_bytes(cached.read_bytes()[:100])
    got = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert got.returncode == 4 and "sha256 mismatch" in got.stderr, got.stderr
    assert not cached.exists()
    # The rerun refetches from the shared tier and lands on the fast path again.
    again = _run(tmp_path, "ensure", "--data-dir", str(out))
    assert again.returncode == 0, again.stderr
    assert cached.is_file()


def test_a_track_row_without_its_original_path_is_refused_before_any_removal(tmp_path: Path) -> None:
    zpath, sid = _export(tmp_path)

    def drop_original(m: dict) -> dict:
        del m["tracks"][sid]["original_path"]
        return m

    bad = _rewritten(zpath, tmp_path / "noorig.zip", drop_original)
    got = _run(tmp_path, "adopt", "--zip", str(bad), "--tag", "fixture-pack-20261013-000052", "--allow-unanalyzed")
    assert got.returncode == 2 and "original_path" in got.stderr, got.stderr
    out = tmp_path / "out"
    imp = [sys.executable, str(FIXTURE), "import", "--zip"]
    assert subprocess.run([*imp, str(zpath), "--data-dir", str(out)], check=False).returncode == 0
    keep = out / "audio" / "keep.wav"
    keep.write_text("x")
    got2 = subprocess.run(
        [*imp, str(bad), "--data-dir", str(out), "--force"], capture_output=True, text=True, check=False
    )
    assert got2.returncode == 2 and "original_path" in got2.stderr, got2.stderr
    assert keep.exists()
