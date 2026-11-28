from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

try:
    from scripts.fixtures.fixture_common import _columns
except ImportError:
    from fixture_common import _columns


def _rewrite_state_paths(con: sqlite3.Connection, manifest: dict[str, Any], data: Path) -> int:
    """Point state.db's audio paths at the unpacked files; returns the tracks rows rewritten.

    Import runs this on the real copy and check runs it on a scratch copy, so a
    schema the writes cannot apply to is refused before anything is removed.
    """
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    rewritten = 0
    for sid, row in manifest["tracks"].items():
        new = str((data / row["bundle_path"]).resolve())
        rewritten += con.execute("UPDATE tracks SET file_path=? WHERE stable_id=?", (new, sid)).rowcount
        if "track_locations" in tables:
            con.execute(
                "UPDATE track_locations SET file_path=?, available=1 WHERE stable_id=? AND kind='local' AND file_path=?",
                (new, sid, row["original_path"]),
            )
            # The bundle carries this one file: any other location row (another
            # copy on the publisher's machine, a remote URL) is audio the app's
            # picker could choose instead, so the track keeps only its own.
            con.execute(
                "DELETE FROM track_locations WHERE stable_id=? AND (file_path IS NULL OR file_path != ?)", (sid, new)
            )
    return rewritten


def _rekordbox_ids(con: sqlite3.Connection, sids: list[str]) -> dict[str, str]:
    """stable_id -> its live rekordbox vendor id, from state.db (empty when the table is absent)."""
    if "track_vendor_ids" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
        return {}
    marks = ",".join("?" * len(sids))
    return {
        sid: str(vid)
        for sid, vid in con.execute(
            f"SELECT stable_id, vendor_id FROM track_vendor_ids WHERE vendor='rekordbox' AND deleted_at IS NULL"
            f" AND stable_id IN ({marks})",
            sids,
        )
    }


def _rewrite_master_paths(
    pcon: sqlite3.Connection, manifest: dict[str, Any], data: Path, rb_ids: dict[str, str]
) -> None:
    """Point each bundled track's own djmdContent row at its unpacked file.

    The row is the one state.db names by rekordbox id, whatever FolderPath it
    holds: export may have found the audio through a track_locations fallback
    while FolderPath was stale, and matching on a path would either miss that
    row or redirect every row sharing the path (an empty one, say).
    """
    if "FolderPath" not in _columns(pcon, "djmdContent"):
        return
    for sid, row in manifest["tracks"].items():
        if sid in rb_ids:
            pcon.execute(
                "UPDATE djmdContent SET FolderPath=? WHERE CAST(ID AS TEXT)=?",
                (str((data / row["bundle_path"]).resolve()), rb_ids[sid]),
            )
