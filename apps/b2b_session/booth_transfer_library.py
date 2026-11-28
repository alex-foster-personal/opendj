"""Resolve owned library copies by audio sha256."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from apps.shared.hashing import HashCache

from . import peer_usb


def library_owners(state_db: Path, sha256: str, size: int, hash_cache: Path) -> list[str]:
    """Stable ids in the library at ``state_db`` whose audio is the file with ``sha256``.

    First the stored ``tracks.content_hash`` (whole-file sha256, with or without the
    ``sha256:`` prefix) and ``audio_hash`` where the column exists. Only on a miss, rows with
    no stored hash are checked lazily: a ``stat`` of each, and a sha256 (cached by path, size
    and mtime in ``hash_cache``) only of files whose size equals ``size``. Never a library
    rehash: a load hashes at most the few files of exactly the same byte count."""
    if not state_db.exists():
        return []
    conn = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tracks)")}
        wanted = (f"sha256:{sha256}", sha256)
        hits: list[str] = []
        for col in (c for c in ("content_hash", "audio_hash") if c in columns):
            hits += [
                sid
                for (sid,) in conn.execute(
                    f"SELECT stable_id FROM tracks WHERE {col} IN (?, ?) AND deleted_at IS NULL ORDER BY stable_id",
                    wanted,
                )
                if sid not in hits
            ]
        if hits:
            return hits
        unhashed = conn.execute(
            "SELECT stable_id, file_path FROM tracks WHERE content_hash IS NULL AND deleted_at IS NULL "
            "AND file_path IS NOT NULL ORDER BY stable_id"
        ).fetchall()
    finally:
        conn.close()
    same_size = [(sid, Path(fp)) for sid, fp in unhashed if _size_or_none(Path(fp)) == size]
    if not same_size:
        return []
    with HashCache(hash_cache) as hashes:
        return [sid for sid, path in same_size if peer_usb.normalize_hash(hashes.hash_with_cache(path)) == sha256]


def _size_or_none(path: Path) -> int | None:
    try:
        return path.stat().st_size
    except OSError:
        return None
