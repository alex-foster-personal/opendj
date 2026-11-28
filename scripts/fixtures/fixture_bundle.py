from __future__ import annotations

import math
import os
import posixpath
import shutil
import sqlite3
import tempfile
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

try:
    from scripts.fixtures.fixture_common import (
        MANIFEST_VERSION,
        SHARE_ARC,
        _MAX_MEMBER_BYTES,
        _MAX_MTIME,
        _MAX_PATH_BYTES,
        _ROOT_DIRS,
        _ROOT_FILES,
        _WINDOWS_RESERVED,
    )
    from scripts.fixtures.fixture_db_rewrite import (
        _rekordbox_ids,
        _rewrite_master_paths,
        _rewrite_state_paths,
    )
except ImportError:
    from fixture_common import (  # type: ignore[no-redef]
        MANIFEST_VERSION,
        SHARE_ARC,
        _MAX_MEMBER_BYTES,
        _MAX_MTIME,
        _MAX_PATH_BYTES,
        _ROOT_DIRS,
        _ROOT_FILES,
        _WINDOWS_RESERVED,
    )
    from fixture_db_rewrite import _rekordbox_ids, _rewrite_master_paths, _rewrite_state_paths  # type: ignore[no-redef]


def _untraced_anlz(pcon: sqlite3.Connection, manifest: dict[str, Any], rb_ids: dict[str, str]) -> str | None:
    """Why a track's ANLZ claim is not where its rekordbox row sends the app, or None.

    The backend reaches a track's analysis through its rekordbox vendor id and that
    ID's live djmdContent.AnalysisDataPath under pioneer-share, so a live row
    pointing anywhere but the claimed ANLZ directory hides the bundled files. A
    track with no rekordbox link or no live row has no analysis the app reads
    (adopt --allow-unanalyzed records it as such) and is left to pack.py.
    """
    for sid, vid in rb_ids.items():
        claims = manifest["tracks"][sid].get("anlz") or []
        if not claims:
            continue
        row = pcon.execute(
            "SELECT AnalysisDataPath FROM djmdContent WHERE CAST(ID AS TEXT)=? AND rb_local_deleted=0", (vid,)
        ).fetchone()
        if row is None:
            continue
        adp = row[0]
        dat = f"{SHARE_ARC}/{adp.lstrip('/')}" if isinstance(adp, str) and adp.startswith("/PIONEER/") else None
        if dat is None or dat not in claims or any(c.rsplit("/", 1)[0] != dat.rsplit("/", 1)[0] for c in claims):
            return (
                f"track {sid}: master.plain.db AnalysisDataPath {adp!r} does not reach its bundled ANLZ "
                f"{sorted(claims)[:3]}"
            )
    return None


def _bundled_library_problem(z: zipfile.ZipFile, manifest: dict[str, Any]) -> str | None:
    """Why the bundle's databases cannot be imported, or None when they can."""
    members = set(z.namelist())
    if "state/state.db" not in members:
        return "bundle has no state/state.db"
    # Import rewrites master.plain.db only when the manifest says it is there, so a
    # bundled one the flag denies would keep the publisher's FolderPaths.
    if bool(manifest.get("has_master_plain_db")) != ("master.plain.db" in members):
        return "manifest has_master_plain_db does not match whether the bundle holds master.plain.db"
    sids = list(manifest["tracks"])
    rb_ids: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("state/state.db", "master.plain.db"):  # state first: it names the master rows
            if name not in members:
                continue
            db = Path(tmp) / Path(name).name
            with z.open(name) as src, open(db, "wb") as dst:  # chunked: a real state.db is gigabytes
                shutil.copyfileobj(src, dst, 1 << 20)
            con = sqlite3.connect(db)
            try:
                # Apply the import's own writes to this scratch copy: a schema they
                # cannot run against fails here, before --force removes anything.
                if name == "master.plain.db":
                    con.execute("SELECT ID, FolderPath FROM djmdContent LIMIT 1").fetchall()
                    _rewrite_master_paths(con, manifest, Path(tmp), rb_ids)
                    if stray := _untraced_anlz(con, manifest, rb_ids):
                        return stray
                    continue
                rb_ids = _rekordbox_ids(con, sids)
                _rewrite_state_paths(con, manifest, Path(tmp))
                marks = ",".join("?" * len(sids))
                # A tombstoned row is not a track the library lists.
                listed = {
                    r[0]
                    for r in con.execute(
                        f"SELECT stable_id FROM tracks WHERE deleted_at IS NULL AND stable_id IN ({marks})", sids
                    )
                }
            except sqlite3.DatabaseError as e:
                return f"bundled {name} is not readable ({e})"
            finally:
                con.close()
            missing = sorted(set(sids) - listed)
            if missing:
                return f"state.db has no live tracks row for {missing}"
    return None


def _windows_component_problem(component: str) -> bool:
    """Whether Windows or ext4 refuses this path component: reserved characters or device names, a trailing dot or space, or an overlong name."""
    return (
        any(ch in '<>:"|?*' or ord(ch) < 32 for ch in component)
        # ext4 caps a name at 255 bytes and NTFS at 255 UTF-16 units; the larger count binds.
        or max(len(component.encode("utf-8")), len(component.encode("utf-16-le")) // 2) > 255
        or component.endswith((".", " "))
        or component.split(".", 1)[0].rstrip(" ").upper() in _WINDOWS_RESERVED
    )


def _fold(name: str) -> str:
    """The name as a case- and normalization-insensitive filesystem compares it.

    casefold alone leaves NFC and NFD spellings of one name distinct, though
    macOS treats them as the same file.
    """
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def _member_name_problem(names: list[str]) -> str | None:
    """Why the zip's member names cannot all be extracted to distinct paths, or None."""
    # Export writes POSIX names; a backslash is a separator on Windows, so it is refused.
    if backslashed := sorted(n for n in names if "\\" in n):
        return f"bundle member names contain a backslash: {backslashed[:5]}"
    # Only canonical names are compared below: `a/./b`, `a/x/../b` and `a//b` all
    # extract onto `a/b`, so names holding such segments are refused outright.
    if odd := sorted(n for n in names if any(seg in ("", ".", "..") for seg in n.rstrip("/").split("/"))):
        return f"bundle member names are not canonical: {odd[:5]}"
    if bad_win := sorted(n for n in names if any(_windows_component_problem(c) for c in n.rstrip("/").split("/"))):
        return f"bundle member names cannot be created on every platform: {bad_win[:5]}"
    # Every component can be valid while the whole name is too long to create.
    if long_names := sorted(n for n in names if len(n.encode()) > _MAX_MEMBER_BYTES):
        return (
            f"bundle member names are longer than {_MAX_MEMBER_BYTES} bytes: {[n[:60] + '...' for n in long_names[:3]]}"
        )
    # Two file members that land on one path, or a file member that is also another
    # member's parent directory, cannot both be extracted, and extraction runs after
    # --force has cleared the target. Names are compared case-folded and Unicode
    # normalized, as on the default macOS and Windows filesystems.
    file_names = [_fold(n.rstrip("/")) for n in names if not n.endswith("/")]
    if dupes := sorted({n for n in file_names if file_names.count(n) > 1}):
        return f"bundle members collide on a case-insensitive filesystem: {dupes[:5]}"
    files = set(file_names)
    # A directory is either an explicit entry (`extra/`) or implied by a member below it.
    dirs = {_fold(n.rstrip("/")) for n in names if n.endswith("/")}
    dirs |= {p.as_posix() for n in names for p in PurePosixPath(_fold(n.rstrip("/"))).parents if p.as_posix() != "."}
    if clash := sorted(files & dirs):
        return f"bundle member is both a file and a directory: {clash[:5]}"
    return None


def _member_path_problem(members: set[str], data: Path) -> str | None:
    """Why some member would land where import cannot guard or create it, or None."""
    if stray := sorted(n for n in members if n not in _ROOT_FILES and not n.startswith(_ROOT_DIRS)):
        return f"bundle members outside {[*_ROOT_FILES, *_ROOT_DIRS]}: {stray[:5]}"
    if too_long := sorted(n for n in members if len(os.fsencode(data / n)) >= _MAX_PATH_BYTES):
        return f"bundle members would reach the {_MAX_PATH_BYTES}-byte path limit under {data}: {[n[:60] for n in too_long[:3]]}"
    return None


def _bundle_problem(z: zipfile.ZipFile, manifest: dict[str, Any], data: Path) -> str | None:
    """Why this bundle cannot be imported into data, or None when it can.

    Everything the import later relies on is checked here, before --force clears
    anything, and `check` runs the same function so a pack is never registered
    with a bundle its importer would refuse.
    """
    if manifest.get("version") != MANIFEST_VERSION:
        return f"manifest version {manifest.get('version')} != {MANIFEST_VERSION}"
    if not isinstance(manifest.get("tracks"), dict) or not manifest["tracks"]:
        return "manifest lists no tracks"
    # Import rewrites each row's paths using both fields, so both must be strings.
    malformed = [
        sid
        for sid, row in manifest["tracks"].items()
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in ("bundle_path", "original_path"))
    ]
    if malformed:
        return f"manifest track rows lack bundle_path/original_path strings: {malformed[:5]}"
    # Every path the manifest names is used after extraction (paths are rewritten
    # to bundle_path, mtimes set on anlz_files, state files expected on disk), so
    # each must be one of the bundled members; members are contained below.
    members = set(z.namelist())
    file_members = {n for n in members if not n.endswith("/")}
    anlz = manifest.get("anlz_files", {})
    named = (
        [row.get("bundle_path") for row in manifest["tracks"].values()]
        + list(anlz)
        + list(manifest.get("state_files", []))
    )
    # A directory entry is a member too, but the manifest's paths must be files.
    stray = [n for n in named if not isinstance(n, str) or n not in file_members or n == "manifest.json"]
    if stray:
        return f"manifest names paths that are not bundled members: {stray[:5]}"
    # A track's anlz list is what marks it analyzed (ensure then wants its rekordbox
    # row), so each entry must be an ANLZ file the bundle carries, mtime and all.
    claims = {sid: row.get("anlz", []) for sid, row in manifest["tracks"].items()}
    unbundled = sorted(
        sid
        for sid, names in claims.items()
        if not isinstance(names, list) or any(not isinstance(n, str) or n not in anlz for n in names)
    )
    if unbundled:
        return f"track anlz entries are not bundled anlz_files for {unbundled[:5]}"
    # Import points tracks.file_path at bundle_path, so it must be the audio export
    # wrote under audio/, never a database or state file that also happens to be a member.
    if not_audio := sorted(
        sid for sid, row in manifest["tracks"].items() if not row["bundle_path"].startswith("audio/")
    ):
        return f"bundle_path is not under audio/ for {not_audio[:5]}"
    # os.utime applies these after extraction, so each must be a time every platform
    # stores exactly: Windows refuses negative timestamps, and ext4 clamps huge ones.
    bad_mtime = [
        n
        for n, t in anlz.items()
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or not 0 <= t <= _MAX_MTIME
    ]
    if bad_mtime:
        return f"anlz_files has mtimes that are not applicable timestamps for {bad_mtime[:5]}"
    # Lexical, not resolved: every member lies under a library root that import
    # requires absent or --force removes first (a link included, never followed),
    # so resolving here would follow a link that is about to go. A name that ".."
    # keeps inside data is refused below with the other names that are not canonical.
    unsafe = [
        n
        for n in members
        if n != "manifest.json"
        and (
            PurePosixPath(n).is_absolute()
            or bool(PureWindowsPath(n).drive)
            or posixpath.normpath(n).split("/")[0] == ".."
        )
    ]
    if unsafe:
        return f"unsafe path in bundle: {unsafe[0]}"
    if problem := _member_name_problem(z.namelist()) or _member_path_problem(members, data):
        return problem
    # Names alone prove nothing about the bytes: read every member against its CRC,
    # so a damaged archive fails here rather than midway through extraction.
    try:
        bad = z.testzip()
    except (zipfile.BadZipFile, OSError, EOFError) as e:
        return f"bundle is damaged ({e})"
    if bad is not None:
        return f"bundle member {bad} is damaged (CRC mismatch)"
    return _bundled_library_problem(z, manifest)
