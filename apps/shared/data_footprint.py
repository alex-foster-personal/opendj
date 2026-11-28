"""Read-only disk footprint of Open DJ's data folders (issue #15212).

One honest answer to "where does Open DJ's disk use live": each known folder
under the engine data root (:func:`apps.shared.engine_data_dir.engine_data_dir`)
and each known satellite folder beside it, with its exact bytes, what writes
it, and whether it is ``regenerable`` (the app can rebuild it, so losing it
costs time, not data).

Strictly read-only: it only stats and lists. Nothing is created, moved,
pruned or deleted here (retention is :mod:`apps.shared.age_retention`).
An absent folder is reported as ``present: false`` with 0 bytes, never an error.

CLI twin: ``python -m scripts.data_footprint``.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path

from apps.shared.engine_data_dir import engine_data_dir


@dataclass(frozen=True)
class FootprintEntry:
    name: str
    path: str
    present: bool
    bytes: int
    writer: str
    regenerable: bool


# (name, path under the data root, writer, regenerable)
DATA_ROOT_ENTRIES: tuple[tuple[str, str, str, bool], ...] = (
    ("state_db", "state/state.db", "engine state database", False),
    ("stems", "state/stems", "stem separation", False),
    ("spotify_backups", "spotify/backups", "Spotify importer pre-import state.db copies", False),
    ("logs", "logs", "engine and webui logs", True),
)

# (name, folder beside the data root, writer, regenerable). On macOS the data
# root's parent is ~/Library/Application Support, where both live.
SATELLITE_ENTRIES: tuple[tuple[str, str, str, bool], ...] = (
    ("diagnostics", "OpenDJ Diagnostics", "performance probe (launchd)", True),
    ("electron_profile", "Open DJ", "Electron shell Chromium profile", True),
)


def _bytes_under(path: Path) -> int:
    """Total size of the regular files at or under ``path``; symlinks are not followed."""
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for dirpath, _dirnames, filenames in os.walk(path):
        for filename in filenames:
            file_path = Path(dirpath) / filename
            if not file_path.is_symlink():
                total += file_path.stat().st_size
    return total


def _entry(name: str, path: Path, writer: str, regenerable: bool) -> FootprintEntry:
    present = path.exists()
    return FootprintEntry(
        name=name,
        path=str(path),
        present=present,
        bytes=_bytes_under(path) if present else 0,
        writer=writer,
        regenerable=regenerable,
    )


def footprint(data_root: Path | None = None) -> list[FootprintEntry]:
    """Every known folder in and beside ``data_root`` (default: the engine data dir)."""
    root = engine_data_dir() if data_root is None else data_root
    entries = [_entry(name, root / rel, writer, regen) for name, rel, writer, regen in DATA_ROOT_ENTRIES]
    entries += [_entry(name, root.parent / rel, writer, regen) for name, rel, writer, regen in SATELLITE_ENTRIES]
    return entries


def footprint_dicts(data_root: Path | None = None) -> list[dict[str, object]]:
    return [asdict(entry) for entry in footprint(data_root)]
