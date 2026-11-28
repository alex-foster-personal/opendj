from __future__ import annotations

import sqlite3
from pathlib import Path

MANIFEST_VERSION = 1

SHARE_ARC = "pioneer-share"
LIBRARY_ROOTS = ("state", "audio", SHARE_ARC, "master.plain.db")  # what an import owns under --data-dir
REPLACED_PREFIX = ".fixture-import.replaced-"  # a library a --force import is replacing

# 2100-01-01T00:00:00Z. Every filesystem a pack lands on must store this exactly:
# ext4 silently clamps past 2446, so a larger bound would pass check and then lose
# the timestamp the ANLZ cache key depends on.
_MAX_MTIME = 4102444800
# macOS refuses any path of 1024 bytes or more (PATH_MAX counts the NUL), Linux
# 4096. Export writes member names of about a hundred bytes, and SQLite opens no
# database under a data dir much past 500 bytes (see _data_dir_problem), so a
# member cap of 512 keeps check predictive for any data dir import can use;
# import also measures each full destination against the macOS limit itself.
_MAX_MEMBER_BYTES = 512
_MAX_PATH_BYTES = 1024
# Everything export writes, and so everything the no---force guard and --force
# cleanup cover: any other member would land on an unguarded path.
_ROOT_DIRS = ("state/", "audio/", SHARE_ARC + "/")
_ROOT_FILES = ("manifest.json", "master.plain.db")

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"{p}{i}" for p in ("COM", "LPT") for i in [*"123456789", "\u00b9", "\u00b2", "\u00b3"]),
}


def _ro_uri(db: Path) -> str:
    """Read-only SQLite URI; as_uri() percent-encodes ? and # so they stay in the path."""
    return Path(db).resolve().as_uri() + "?mode=ro"


def _vacuum_copy(src: Path, dst: Path) -> None:
    con = sqlite3.connect(_ro_uri(src), uri=True)
    try:
        con.execute("VACUUM INTO ?", (str(dst),))
    finally:
        con.close()


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
