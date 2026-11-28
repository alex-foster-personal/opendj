"""Folder-import library seeding for LIBM-131 add-member guards (issue #11333).

Copies manifest-verified audio into a disposable directory, then writes tracks
through production ``run_folder_import`` only. Callers map playlist indices
onto ``stable_id`` values ordered by ``file_path``.
"""

from __future__ import annotations

import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from apps.engine_core.setup import detect, importer
from apps.sync.usb.pioneer.fixture_resolver import FIXTURES_ROOT, verify_fixture_manifest

LIBM130_SLUG = "libm130-folder-import"
TRACK_NAME_PREFIX = "libm131-"


@dataclass(frozen=True)
class FolderImportedLibrary:
    """A disposable ``state.db`` produced only by folder import."""

    state_db: Path
    stable_ids: tuple[str, ...]


def _manifest_templates() -> list[str]:
    manifest = verify_fixture_manifest(LIBM130_SLUG)
    return sorted(manifest["files"])


def seed_verified_music_dir(music: Path, count: int) -> None:
    """Copy ``count`` verified audio files into ``music``, each under a unique name."""
    if count < 1:
        raise ValueError(f"count must be positive, got {count}")
    templates = _manifest_templates()
    music.mkdir(parents=True, exist_ok=True)
    for index in range(count):
        rel = templates[index % len(templates)]
        source = FIXTURES_ROOT / rel
        dest = music / f"{TRACK_NAME_PREFIX}{index:05d}{Path(rel).suffix}"
        shutil.copy2(source, dest)


def import_folder_library(data_dir: Path, music: Path, *, expected_tracks: int) -> FolderImportedLibrary:
    """Run production folder import and return stable ids sorted by ``file_path``."""
    outcome = importer.run_folder_import(data_dir, emit=lambda *_: None, roots=[music])
    assert outcome.tracks == expected_tracks, outcome
    state_db = data_dir / "state" / detect.STATE_DB_NAME
    conn = sqlite3.connect(f"file:{state_db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT stable_id, file_path, stable_id_tier FROM tracks WHERE deleted_at IS NULL ORDER BY file_path"
        ).fetchall()
    finally:
        conn.close()
    assert len(rows) == expected_tracks, len(rows)
    for stable_id, file_path, tier in rows:
        name = Path(file_path).name
        assert name.startswith(TRACK_NAME_PREFIX), (stable_id, file_path)
        assert tier == "inferred", (stable_id, tier)
    stable_ids = tuple(row[0] for row in rows)
    assert len(set(stable_ids)) == expected_tracks, "folder import must mint one id per file"
    return FolderImportedLibrary(state_db=state_db, stable_ids=stable_ids)


def build_folder_imported_library(root: Path, track_count: int) -> FolderImportedLibrary:
    """One music tree, one import, one disposable state database under ``root``."""
    music = root / "music"
    data_dir = root / "data"
    seed_verified_music_dir(music, track_count)
    return import_folder_library(data_dir, music, expected_tracks=track_count)
