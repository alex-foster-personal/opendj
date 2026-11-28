"""Real-SQLite coverage for owner-record reconciliation on agentbox."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.shared.crate_state import (
    audit_snapshot,
    build_snapshot,
    normalise_manifest,
    reconcile_snapshot,
    snapshot_digest,
    snapshot_from_manifest,
)
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter, compute_playlist_id

pytestmark = pytest.mark.requirement("INFRA-01")

OWNER_SID = "1" * 40
STALE_REPLICA_SID = "2" * 40
PLAYLIST_ID = compute_playlist_id("rekordbox", "rb-base")


def _write_library(path: Path, *, stable_id: str, title: str) -> None:
    conn = state_db.open_rw(path)
    writer = StateWriter(conn, actor="crate-state-test")
    try:
        writer.upsert_track(
            stable_id=stable_id,
            stable_id_tier="inferred",
            title=title,
            artists=["Vintage Culture"],
            album="Base",
            isrc=None,
            duration_ms=180_000,
            file_path=f"/Users/user/Music/{title}.mp3",
            content_hash=None,
        )
        writer.set_vendor_id(stable_id, "rekordbox", "rb-tina")
        writer.set_field(
            stable_id,
            "bpm",
            128.0,
            source="rekordbox",
            modified_at="2026-08-18T00:00:00+00:00",
        )
        writer.insert_playlist(
            playlist_id=PLAYLIST_ID,
            name="Base",
            vendor="rekordbox",
            vendor_pl_id="rb-base",
        )
        writer.set_playlist_memberships(PLAYLIST_ID, [stable_id])
    finally:
        writer.close()
        conn.close()


def test_playlist_identity_reconciles_from_records_and_second_run_is_noop(
    tmp_path: Path,
) -> None:
    owner = tmp_path / "owner" / "state.db"
    replica = tmp_path / "replica" / "state.db"
    _write_library(owner, stable_id=OWNER_SID, title="Tina")
    _write_library(replica, stable_id=STALE_REPLICA_SID, title="Old Tina")

    snapshot = build_snapshot(owner, playlist_name="Base")
    assert snapshot["playlists"] == [
        {
            "playlist_id": PLAYLIST_ID,
            "name": "Base",
            "vendor": "rekordbox",
            "vendor_pl_id": "rb-base",
            "stable_ids": [OWNER_SID],
        }
    ]

    first = reconcile_snapshot(
        replica,
        snapshot,
        backup_dir=tmp_path / "backups",
    )
    second = reconcile_snapshot(
        replica,
        snapshot,
        backup_dir=tmp_path / "backups",
    )

    assert first["ok"] is True
    assert first["changed"] > 0
    assert Path(str(first["backup"])).is_file()
    assert second == {
        "ok": True,
        "changed": 0,
        "backup": None,
        "expected_digest": snapshot_digest(snapshot),
        "actual_digest": snapshot_digest(snapshot),
        "expected_tracks": 1,
        "actual_tracks": 1,
        "expected_playlists": 1,
        "actual_playlists": 1,
    }
    assert audit_snapshot(replica, snapshot)["ok"] is True

    conn = sqlite3.connect(replica)
    try:
        members = conn.execute(
            "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? ORDER BY position",
            (PLAYLIST_ID,),
        ).fetchall()
    finally:
        conn.close()
    assert members == [(OWNER_SID,)]


def test_manifest_library_digest_rejects_tampering(tmp_path: Path) -> None:
    owner = tmp_path / "owner" / "state.db"
    _write_library(owner, stable_id=OWNER_SID, title="Tina")
    snapshot = build_snapshot(owner, playlist_name="Base")
    manifest: dict[str, object] = {
        "library": snapshot,
        "library_digest": snapshot_digest(snapshot),
    }
    assert snapshot_from_manifest(manifest) == snapshot

    snapshot["tracks"][0]["title"] = "Not Tina"  # type: ignore[index]
    with pytest.raises(RuntimeError, match="digest mismatch"):
        snapshot_from_manifest(manifest)


def test_manifest_normalisation_records_and_removes_unwritable_eav_fields(
    tmp_path: Path,
) -> None:
    """``spectral_flux`` stands in for a field an older schema-v3 producer
    may include but that has no ``WRAPPED_FIELDS`` membership and so the
    production writer cannot reproduce it. Not ``clipped_peak_count``: the
    af--analysis-retention migration wrapped that field (it is now genuinely
    writable), so using it here would test a field that is no longer
    unwritable and this assertion would go stale silently."""
    owner = tmp_path / "owner" / "state.db"
    _write_library(owner, stable_id=OWNER_SID, title="Tina")
    snapshot = build_snapshot(owner, playlist_name="Base")
    snapshot["tracks"][0]["fields"].append(  # type: ignore[index]
        {
            "field_name": "spectral_flux",
            "value": 3,
            "source": "inferred",
            "modified_at": "2026-08-18T00:00:00+00:00",
        }
    )
    original_digest = snapshot_digest(snapshot)
    manifest: dict[str, object] = {
        "library": snapshot,
        "library_digest": original_digest,
    }

    normalise_manifest(manifest)

    assert manifest["source_library_digest"] == original_digest
    assert manifest["library_digest"] != original_digest
    fields = manifest["library"]["tracks"][0]["fields"]  # type: ignore[index]
    assert {field["field_name"] for field in fields} == {"bpm"}
    assert snapshot_from_manifest(manifest) == manifest["library"]
