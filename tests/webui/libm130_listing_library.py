"""Disposable MDT_DATA_DIR libraries for LIBM-130 folder-import listing guards."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from PIL import Image

from apps.engine_core.setup import importer
from apps.engine_core.setup.detect import STATE_DB_NAME
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.sync.usb.pioneer.fixture_resolver import FIXTURES_ROOT, verify_fixture_manifest

LIBM130_SLUG = "libm130-folder-import"
SHAPES = ("file", "location", "missing", "streaming", "pathless")
NOW = "2026-09-25T00:00:00Z"


def _write_cover_jpeg(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), (90, 20, 160)).save(path, format="JPEG")


def copy_verified_import_slots(music: Path, slots: int) -> list[Path]:
    """Copy manifest-checked bytes into ``music`` with unique basenames."""
    manifest = verify_fixture_manifest(LIBM130_SLUG)
    rels = sorted(manifest["files"])
    music.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for index in range(slots):
        rel = rels[index % len(rels)]
        src = (FIXTURES_ROOT / rel).resolve()
        slot_dir = music / f"slot-{index:02d}"
        slot_dir.mkdir(parents=True, exist_ok=True)
        target = slot_dir / f"track{src.suffix.lower()}"
        shutil.copy2(src, target)
        written.append(target)
    return written


def seed_listing_library(root: Path, *, track_count: int) -> tuple[Path, Path, list[str]]:
    """Import locked audio via production folder import; return (data_dir, state_path, stable_ids)."""
    data_dir = root / "data"
    music = root / "music"
    copy_verified_import_slots(music, track_count)
    outcome = importer.run_folder_import(data_dir, emit=lambda *_: None, roots=[music])
    assert outcome.tracks_written == track_count, outcome
    state_path = data_dir / "state" / STATE_DB_NAME
    stable_ids = _stable_ids_in_order(state_path, track_count)
    _apply_residency_shapes(state_path, stable_ids)
    return data_dir, state_path, stable_ids


def _stable_ids_in_order(state_path: Path, limit: int) -> list[str]:
    conn = sqlite3.connect(state_path)
    try:
        rows = conn.execute(
            "SELECT stable_id FROM tracks WHERE deleted_at IS NULL ORDER BY stable_id LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    stable_ids = [str(row[0]) for row in rows]
    assert len(stable_ids) == limit, stable_ids
    return stable_ids


def _apply_residency_shapes(state_path: Path, stable_ids: list[str]) -> None:
    conn = state_db.open_rw(state_path)
    writer = StateWriter(conn, actor="libm130-listing-guard")
    try:
        for index, stable_id in enumerate(stable_ids):
            shape = SHAPES[index % len(SHAPES)]
            row = conn.execute("SELECT file_path FROM tracks WHERE stable_id = ?", (stable_id,)).fetchone()
            assert row is not None, stable_id
            file_path = row[0]
            assert file_path, f"folder import must leave a path before shaping ({stable_id})"
            real = Path(file_path)
            if shape == "file":
                _write_cover_jpeg(real.parent / "cover.jpg")
            elif shape == "location":
                relocated = real.parent / f"relocated-{index:02d}{real.suffix}"
                stale = real.parent / f"moved-away-{index:02d}{real.suffix}"
                real.rename(relocated)
                conn.execute(
                    "UPDATE tracks SET file_path = ?, updated_at = ? WHERE stable_id = ?",
                    (str(stale), NOW, stable_id),
                )
                writer.upsert_track_location(
                    stable_id=stable_id,
                    kind="local",
                    file_path=str(relocated),
                )
                _write_cover_jpeg(relocated.parent / "cover.jpg")
            elif shape == "missing":
                missing = real.parent / f"never-existed-{index:02d}{real.suffix}"
                conn.execute("DELETE FROM track_locations WHERE stable_id = ?", (stable_id,))
                conn.execute(
                    "UPDATE tracks SET file_path = ?, updated_at = ? WHERE stable_id = ?",
                    (str(missing), NOW, stable_id),
                )
            elif shape == "streaming":
                conn.execute("DELETE FROM track_locations WHERE stable_id = ?", (stable_id,))
                conn.execute(
                    "UPDATE tracks SET file_path = ?, updated_at = ? WHERE stable_id = ?",
                    (f"spotify:track:{index}", NOW, stable_id),
                )
            elif shape == "pathless":
                conn.execute("DELETE FROM track_locations WHERE stable_id = ?", (stable_id,))
                conn.execute(
                    "UPDATE tracks SET file_path = NULL, updated_at = ? WHERE stable_id = ?",
                    (NOW, stable_id),
                )
            else:
                raise AssertionError(f"unknown shape {shape!r}")
        writer.close()
        conn.commit()
    finally:
        conn.close()


def seed_playlists(
    state_path: Path, stable_ids: list[str], *, small_id: str, large_id: str, small: int, large: int
) -> None:
    conn = sqlite3.connect(state_path)
    try:
        for playlist_id, size in ((small_id, small), (large_id, large)):
            conn.execute(
                "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, "
                "created_at, updated_at) VALUES (?, ?, 'webui', ?, ?, ?)",
                (playlist_id, playlist_id, playlist_id, NOW, NOW),
            )
            conn.executemany(
                "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES (?, ?, ?)",
                [(playlist_id, stable_ids[index], index) for index in range(size)],
            )
        conn.commit()
    finally:
        conn.close()
