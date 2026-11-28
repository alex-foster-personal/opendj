"""Fixture packs round-trip through the project tier without GitHub (private-path-redacted)."""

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

from tests.sync.usb.anlz_bytes import grid, pmai, pqtz

ROOT = Path(__file__).resolve().parents[2]
PACK = ROOT / "scripts" / "fixtures" / "pack.py"
FIXTURE = ROOT / "scripts" / "fixtures" / "fixture.py"


# Runs pack.py as it runs on Windows, where st_ctime_ns is the creation time. The
# modules that branch on the platform when imported are imported first, as they
# are on this host, so only pack.py's own platform test sees "win32".
_AS_WINDOWS = (
    "import runpy, shutil, socket, sqlite3, subprocess, sys, tempfile, zipfile; "
    "sys.platform = 'win32'; sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
)

# Remote mode resolves a Mac /Users path to exactly what the path map rewrites it
# to, and refuses it when the map rewrites nothing (resolve_library_path, step 3).
# A test machine has no /Users home to unpack under, so this asks the production
# map, loaded as the served process loads it, that same question unpatched.
_REWRITE = """
import json, sys
from apps.shared import platform_paths as pp
print(json.dumps(pp._rewrite_with_path_map(sys.argv[1], pp.load_path_map())))
"""

_SERVE_CHECK = """
import json, sqlite3, sys
from pathlib import Path
from apps.shared.platform_paths import load_path_map, resolve_asset_path
from apps.shared.state.locations import local_audio_path_raw, mapped_audio_path_if_materialised
data, ids = Path(sys.argv[1]), sys.argv[2].split(",")
pm = load_path_map()
state = sqlite3.connect((data / "state" / "state.db").as_uri() + "?mode=ro", uri=True)
plain = sqlite3.connect((data / "master.plain.db").as_uri() + "?mode=ro", uri=True)
audio, anlz = 0, 0
for sid in ids:
    raw, _ = local_audio_path_raw(state, sid, path_map=pm)
    mapped = mapped_audio_path_if_materialised(raw, path_map=pm) if raw else None
    if mapped is not None and mapped.is_relative_to(data):
        audio += 1
    link = state.execute("SELECT vendor_id FROM track_vendor_ids WHERE stable_id=? AND vendor='rekordbox'"
                         " AND deleted_at IS NULL", (sid,)).fetchone()
    adp = link and plain.execute("SELECT AnalysisDataPath FROM djmdContent WHERE ID=? AND rb_local_deleted=0",
                                 (str(link[0]),)).fetchone()
    dat = resolve_asset_path(adp[0], path_map=pm).resolved if adp and adp[0] else None
    if dat is not None and dat.is_relative_to(data) and dat.read_bytes()[:4] == b"PMAI":
        anlz += 1
print(json.dumps([audio, anlz]))
"""


def _library(tmp: Path, seconds: int = 1) -> tuple[Path, str]:
    """A library written by the REAL state CLI (init + ingest-folder), over a real WAV.

    No hand-made schema or analysis rows: the production ingest owns every row, so a
    schema change that breaks fixture.py's queries breaks this test too.
    """
    data = tmp / "lib" / "data"
    audio = tmp / "lib" / "music" / "a.wav"
    audio.parent.mkdir(parents=True)
    data.mkdir(parents=True)
    with wave.open(str(audio), "wb") as w:  # a square wave, one second unless asked
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"".join(struct.pack("<h", 8000 if (i // 50) % 2 else -8000) for i in range(44100 * seconds)))
    env = {**os.environ, "MDT_DATA_DIR": str(data)}
    env.pop("WEB_CONCURRENCY", None)
    cli = [sys.executable, "-m", "apps.shared.state.cli"]
    subprocess.run([*cli, "init"], check=True, cwd=ROOT, env=env, capture_output=True)
    subprocess.run(
        [*cli, "ingest-folder", "--root", str(audio.parent), "--write"],
        check=True,
        cwd=ROOT,
        env=env,
        capture_output=True,
    )
    con = sqlite3.connect(data / "state" / "state.db")
    rows = con.execute("SELECT stable_id, file_path FROM tracks WHERE deleted_at IS NULL").fetchall()
    con.close()
    assert len(rows) == 1 and Path(rows[0][1]).resolve() == audio.resolve(), rows
    return data, rows[0][0]


def _export(tmp: Path, seconds: int = 1) -> tuple[Path, str]:
    data, sid = _library(tmp, seconds)
    zpath = tmp / "x.zip"
    # The ingest-only library has no ANLZ; real packs never pass this flag.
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
    return zpath, sid


def _env(tmp: Path) -> dict[str, str]:
    return {
        **os.environ,
        "ODJ_FIXTURE_SHARED": str(tmp / "shared"),
        "ODJ_FIXTURE_CACHE": str(tmp / "cache"),
        # A repo that cannot resolve keeps the test off the network: GitHub
        # errors are logged and the caches are used.
        "ODJ_FIXTURE_REPO": "invalid/./repo",
        "GH_TOKEN": "",
    }


def _run(tmp: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PACK), *args], capture_output=True, text=True, env=_env(tmp), check=False
    )


def _adopted(tmp_path: Path, tag: str) -> None:
    zpath, _ = _export(tmp_path)
    assert _run(tmp_path, "adopt", "--zip", str(zpath), "--tag", tag, "--allow-unanalyzed").returncode == 0


def _rekordbox_mapped(tmp: Path) -> tuple[Path, str, Path]:
    """The ingest library plus a rekordbox mapping whose ANLZ files sit in a share root.

    No repo CLI writes master.plain.db (it is decrypted from rekordbox) and a
    captured ANLZ or master db is a real library, which cannot enter this
    repository, so the rekordbox side is built: only the djmdContent, djmdGenre
    and djmdCue columns the backend reads, and a .DAT whose PQTZ beat grid is
    laid out byte by byte by the same builder the stick ANLZ tests use. The
    state side comes from the real CLI.
    """
    data, sid = _library(tmp)
    adp = "/PIONEER/USBANLZ/ab1/0000-1111/ANLZ0000.DAT"
    share = tmp / "silver-crate" / "pioneer-share"
    dat = share / adp.lstrip("/")
    dat.parent.mkdir(parents=True)
    dat.write_bytes(pmai(pqtz(grid(500, 120.0, 8))))  # 8 beats at 120 BPM from 0.5 s
    os.utime(dat, (1_700_000_000, 1_700_000_000))
    con = sqlite3.connect(data / "master.plain.db")
    con.execute("CREATE TABLE djmdGenre (ID TEXT, Name TEXT, rb_local_deleted INTEGER)")
    con.execute(
        "CREATE TABLE djmdContent (ID TEXT, FolderPath TEXT, ImagePath TEXT, AnalysisDataPath TEXT, Length INTEGER, "
        "Commnt TEXT, GenreID TEXT, rb_local_deleted INTEGER)"
    )
    con.execute(
        "CREATE TABLE djmdCue (ID TEXT, ContentID TEXT, Kind INTEGER, InMsec INTEGER, InFrame INTEGER, InMpegFrame INTEGER, "
        "InMpegAbs INTEGER, OutMsec INTEGER, OutFrame INTEGER, ActiveLoop INTEGER, BeatLoopSize INTEGER, "
        "ColorTableIndex INTEGER, Comment TEXT, updated_at TEXT, rb_local_deleted INTEGER)"
    )
    con.execute(
        "INSERT INTO djmdContent VALUES ('77', ?, '', ?, 1, '', NULL, 0)", (str(tmp / "lib" / "music" / "a.wav"), adp)
    )
    con.commit()
    con.close()
    con = sqlite3.connect(data / "state" / "state.db")
    con.execute("INSERT INTO track_vendor_ids (stable_id, vendor, vendor_id) VALUES (?, 'rekordbox', '77')", (sid,))
    con.commit()
    con.close()
    return data, sid, dat


def _rewritten(
    zpath: Path, out: Path, edit: object, extra: dict[str, bytes] | None = None, drop: tuple[str, ...] = ()
) -> Path:
    """A copy of zpath whose manifest went through edit(manifest) -> manifest, plus extra members, minus drop."""
    assert callable(edit)
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            if item.filename in drop:
                continue
            data = src.read(item)
            if item.filename == "manifest.json":
                data = json.dumps(edit(json.loads(data))).encode()
            dst.writestr(item, data)
        for name, body in (extra or {}).items():
            dst.writestr(name, body)
    return out


def _analyzed_zip(tmp: Path) -> tuple[Path, str]:
    data, sid, dat = _rekordbox_mapped(tmp)
    zpath = tmp / "x.zip"
    src_env = {**os.environ, "MDT_LIBRARY_MODE": "remote", "MDT_CRATE_ROOT": str(dat.parents[5])}
    subprocess.run(
        [sys.executable, str(FIXTURE), "export", "--data-dir", str(data), "--pick", "1", "--out", str(zpath)],
        check=True,
        env=src_env,
    )
    return zpath, sid


def _with_master_db(zpath: Path, out: Path, sql: str, member: str = "master.plain.db") -> Path:
    """A copy of zpath whose bundled database member had sql applied."""
    work = out.with_suffix(".db")
    with zipfile.ZipFile(zpath) as src:
        work.write_bytes(src.read(member))
    con = sqlite3.connect(work)
    con.execute(sql)
    con.commit()
    con.close()
    with zipfile.ZipFile(zpath) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, work.read_bytes() if item.filename == member else src.read(item))
    return out


def _interrupted(data: Path, owned: bool = True) -> Path:
    """The dir a run killed mid-import leaves: its marker, the library it moved aside, a partial import."""
    aside = data / ".fixture-pack.old-424242"
    (aside / "audio").mkdir(parents=True)
    (aside / "audio" / "keep.wav").write_text("x")
    (aside / ".moved").touch()
    if owned:  # a pack wrote the library; otherwise only that run's --force let it be replaced
        (aside / ".owned").touch()
    (data / "audio").mkdir()
    (data / "audio" / "partial.wav").write_text("half")
    (data / ".fixture-pack.importing").write_text("fixture-pack-20261013-000127")
    return aside / "audio" / "keep.wav"


def _cached_zip(tmp: Path, tag: str) -> Path:
    cached = tmp / "cache" / tag / "odj-fixture.zip"
    assert cached.is_file(), sorted(p.name for p in (tmp / "cache").iterdir())
    return cached


def _location_row(con: sqlite3.Connection, sid: str, path: str) -> None:
    con.execute(
        "INSERT INTO track_locations (stable_id, kind, role, file_path, available, created_at, updated_at)"
        " VALUES (?, 'local', 'alternate', ?, 0, '2026-10-13T00:00:00Z', '2026-10-13T00:00:00Z')",
        (sid, path),
    )


def _old_library(out: Path) -> dict[Path, bytes]:
    """A library an earlier import left: the files a failed --force import must hand back intact."""
    files = {
        out / "state" / "state.db": b"earlier state",
        out / "audio" / "old.wav": b"earlier audio",
        out / "pioneer-share" / "old" / "ANLZ0000.DAT": b"earlier anlz",
        out / "master.plain.db": b"earlier master",
    }
    for f, body in files.items():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(body)
    return files


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
