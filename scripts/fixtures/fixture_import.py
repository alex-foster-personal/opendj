from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

try:
    from scripts.fixtures.fixture_bundle import _bundle_problem
    from scripts.fixtures.fixture_common import LIBRARY_ROOTS, REPLACED_PREFIX
    from scripts.fixtures.fixture_db_rewrite import _rekordbox_ids, _rewrite_master_paths, _rewrite_state_paths
except ImportError:
    from fixture_bundle import _bundle_problem  # type: ignore[no-redef]
    from fixture_common import LIBRARY_ROOTS, REPLACED_PREFIX  # type: ignore[no-redef]
    from fixture_db_rewrite import _rekordbox_ids, _rewrite_master_paths, _rewrite_state_paths  # type: ignore[no-redef]


def cmd_check(a: argparse.Namespace) -> int:
    """Validate a bundle exactly as import would, writing nothing."""
    with zipfile.ZipFile(a.zip) as z, tempfile.TemporaryDirectory() as tmp:
        problem = _bundle_problem(z, json.loads(z.read("manifest.json")), Path(tmp).resolve())
    if problem:
        print(f"[FAIL] {problem}", file=sys.stderr)
        return 2
    print("[OK] bundle imports")
    return 0


def _remove(path: Path) -> None:
    """Remove path whatever it is: a directory tree, a file, or a link (never followed)."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _data_dir_problem(data: Path) -> str | None:
    """Why the libraries cannot be opened under data, or None when they can.

    SQLite refuses database paths past its own limit (about 500 bytes on Linux),
    so a long enough data dir would extract every file and then fail on state.db.
    A scratch database at least as long a path as either library's is opened here,
    before --force removes anything.
    """
    # Named for this run alone, so a file of the same name already there is never
    # touched; the name is longer than state/state.db and master.plain.db.
    fd, name = tempfile.mkstemp(prefix=".fixture-probe-", suffix=".db", dir=data)
    os.close(fd)
    probe = Path(name)
    try:
        con = sqlite3.connect(probe)
        try:
            con.execute("PRAGMA user_version = 1")  # writes the header, as creating a library would
        finally:
            con.close()
    except sqlite3.Error as e:
        return f"SQLite cannot open a database under {data} ({e}); use a shorter --data-dir"
    finally:
        probe.unlink(missing_ok=True)
    return None


def _put_back_replaced(aside: Path, data: Path, moved: list[str], installing: bool) -> None:
    """Move the roots a failed forced import set aside back, clearing what it wrote first.

    Before installing began only the move itself can have failed: the roots not yet
    moved are still the earlier library's and stay where they are.
    """
    if installing:
        for root in LIBRARY_ROOTS:
            _remove(data / root)
    for root in moved:
        (aside / root).rename(data / root)
    if aside.exists():
        aside.rmdir()


def cmd_import(a: argparse.Namespace) -> int:
    data = Path(a.data_dir).expanduser().resolve()
    # A forced import killed midway leaves the library it replaced here; only a
    # person can tell whether to restore or drop it, so nothing runs over it.
    replaced = sorted(data.glob(f"{REPLACED_PREFIX}*")) if data.is_dir() else []
    if replaced:
        print(
            f"[FAIL] {replaced[0]} holds the library an interrupted --force import replaced; "
            f"move its contents back into {data} or delete it, then rerun",
            file=sys.stderr,
        )
        return 2
    # Extraction overwrites, and --force replaces, these; without --force none may be there.
    # A link counts even when it dangles: extraction would write through it.
    held = [n for n in LIBRARY_ROOTS if os.path.lexists(data / n)]
    if held and not a.force:
        print(f"[FAIL] {data} already holds {held}; pass --force to overwrite", file=sys.stderr)
        return 2
    data.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(a.zip) as z:
        manifest = json.loads(z.read("manifest.json"))
        problem = _bundle_problem(z, manifest, data) or _data_dir_problem(data)
        if problem:
            print(f"[FAIL] {problem}", file=sys.stderr)
            return 2
        # A forced import replaces the library outright: anything the earlier one
        # left (stems, lyrics, ANLZ siblings) must not outlive it. It is renamed
        # aside, not deleted, until the new one is complete, so a failure anywhere
        # below (disk full, permissions, SQLite) puts it back.
        aside = data / f"{REPLACED_PREFIX}{os.getpid()}"
        moved: list[str] = []
        installing = False
        try:
            if held:
                aside.mkdir()
                for root in held:
                    (data / root).rename(aside / root)
                    moved.append(root)
            installing = True
            rewritten = _install(z, manifest, data)
        except BaseException:
            if held:
                try:
                    _put_back_replaced(aside, data, moved, installing)
                except OSError as e:
                    print(
                        f"[FAIL] the import failed and putting the earlier library back failed too ({e}); "
                        f"it is in {aside}",
                        file=sys.stderr,
                    )
                    raise
                print(f"[FAIL] the import failed; the earlier library was put back in {data}", file=sys.stderr)
            raise
    if held:
        _remove(aside)
    ok = [sid for sid, row in manifest["tracks"].items() if (data / row["bundle_path"]).exists()]
    print(f"[OK] {len(ok)} of {len(manifest['tracks'])} tracks unpacked, {rewritten} track paths rewritten -> {data}")
    print(f"     start: python -m apps.engine_core serve --data-dir {data}")
    print(f"     stable_ids: {','.join(ok)}")
    return 0 if len(ok) == len(manifest["tracks"]) else 1


def _install(z: zipfile.ZipFile, manifest: dict[str, Any], data: Path) -> int:
    """Extract a checked bundle into data and point its libraries there; returns the paths rewritten."""
    for name in z.namelist():
        if name == "manifest.json":
            continue
        if name.endswith("/"):  # a directory entry
            (data / name).mkdir(parents=True, exist_ok=True)
            continue
        dest = (data / name).resolve()  # contained: _bundle_problem checked every member
        dest.parent.mkdir(parents=True, exist_ok=True)
        with z.open(name) as src, open(dest, "wb") as dst:
            shutil.copyfileobj(src, dst)
    for arc, mtime in manifest.get("anlz_files", {}).items():
        os.utime(data / arc, (mtime, mtime))  # keeps the bundled anlz-cache entries valid
    for stale in ("state.db-wal", "state.db-shm"):
        (data / "state" / stale).unlink(missing_ok=True)
    con = sqlite3.connect(data / "state" / "state.db")
    try:
        rb_ids = _rekordbox_ids(con, list(manifest["tracks"]))
        rewritten = _rewrite_state_paths(con, manifest, data)
        con.commit()
    finally:
        con.close()
    if manifest.get("has_master_plain_db"):
        pcon = sqlite3.connect(data / "master.plain.db")
        try:
            _rewrite_master_paths(pcon, manifest, data, rb_ids)
            pcon.commit()
        finally:
            pcon.close()
    return rewritten
