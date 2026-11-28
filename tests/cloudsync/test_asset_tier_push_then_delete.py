"""Push-then-delete policy outcomes after produce (split from test_asset_tier_writes).

Issue #11063 (parent #1390): sibling module under the 600-line gate.

[if] push-then-delete diverges from ADR 06 [then] produced bytes are lost or kept wrong, [else stop].
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.cloud import asset_store, hydration, transfer_status
from apps.cloud.config import CloudConfig

from .conftest import InMemoryAssetS3
from .test_asset_tier import (
    _seed_local_location,
    _seed_machine,
    _seed_policy,
    _seed_track,
    _sha,
    _write,
)

pytestmark = pytest.mark.requirement("CAT-04")


def test_push_then_delete_keeps_a_pinned_local_file(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    body = b"produced stems"
    produced = _write(tmp_path / "out" / "bundle.zip", body)
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "pinned", asset_kind="stem_bundle")

    outcome = hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=produced,
        asset_kind="stem_bundle",
    )
    assert outcome.local_action == "kept"
    assert outcome.uploaded is True
    assert outcome.local_path == produced
    assert produced.exists()
    assert asset_store.object_exists(cfg, fake_s3, _sha(body)) is True

    row = conn.execute(
        "SELECT remote_url, content_hash, available, origin_device_id "
        "FROM track_locations WHERE stable_id = 't1' AND kind = 'remote'"
    ).fetchone()
    assert row == (outcome.object_key, _sha(body), 1, "m1")


def test_push_then_delete_moves_a_cached_file_into_the_cache(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    body = b"produced stems"
    produced = _write(tmp_path / "out" / "bundle.zip", body)
    cache_dir = tmp_path / "cache"
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "cached", asset_kind="stem_bundle")
    _seed_local_location(conn, "t1", produced)

    outcome = hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=produced,
        asset_kind="stem_bundle",
        cache_dir=cache_dir,
    )
    assert outcome.local_action == "cached"
    assert not produced.exists()
    assert outcome.local_path == hydration.cache_path(cache_dir, _sha(body))
    assert outcome.local_path is not None
    assert outcome.local_path.read_bytes() == body
    available = conn.execute("SELECT available FROM track_locations WHERE stable_id='t1' AND kind='local'").fetchone()
    assert available == (0,)


def test_push_then_delete_needs_a_cache_dir_before_it_moves_anything(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    produced = _write(tmp_path / "out" / "bundle.zip", b"produced stems")
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "cached", asset_kind="stem_bundle")
    with pytest.raises(hydration.HydrationError):
        hydration.apply_policy_after_produce(
            conn,
            fake_s3,
            cfg,
            stable_id="t1",
            machine_id="m1",
            local_path=produced,
            asset_kind="stem_bundle",
        )
    assert produced.exists()


@pytest.mark.parametrize("mode", ["stream", "excluded"])
def test_push_then_delete_removes_the_local_copy_under_stream_and_excluded(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
    mode: str,
):
    body = b"produced stems"
    produced = _write(tmp_path / "out" / "bundle.zip", body)
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", mode, asset_kind="stem_bundle")

    outcome = hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=produced,
        asset_kind="stem_bundle",
    )
    assert outcome.local_action == "deleted"
    assert outcome.local_path is None
    assert not produced.exists()
    # Deleted locally ONLY because the bytes are readable back from R2.
    assert asset_store.object_exists(cfg, fake_s3, _sha(body)) is True


@pytest.mark.requirement("LIBUX-13")
def test_a_failed_upload_never_deletes_or_leaves_active_transfer_state(
    conn: sqlite3.Connection, cfg: CloudConfig, tmp_path: Path
):
    """[if] upload fails before delete [then] local file stays and transfer clears, [else stop]."""
    s3 = InMemoryAssetS3(fail_puts=True)
    produced = _write(tmp_path / "out" / "bundle.zip", b"produced stems")
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "stream", asset_kind="stem_bundle")

    with pytest.raises((asset_store.AssetStoreError, hydration.HydrationError)):
        hydration.apply_policy_after_produce(
            conn,
            s3,
            cfg,
            stable_id="t1",
            machine_id="m1",
            local_path=produced,
            asset_kind="stem_bundle",
        )
    assert produced.exists()
    assert conn.execute("SELECT COUNT(*) FROM track_locations WHERE kind='remote'").fetchone() == (0,)
    assert transfer_status.transfer_for("t1") is None


def test_push_then_delete_is_idempotent_for_a_second_producer_run(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    body = b"produced stems"
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "pinned", asset_kind="stem_bundle")

    first = hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=_write(tmp_path / "a" / "bundle.zip", body),
        asset_kind="stem_bundle",
    )
    second = hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=_write(tmp_path / "b" / "bundle.zip", body),
        asset_kind="stem_bundle",
    )
    assert first.object_key == second.object_key
    assert first.uploaded is True
    assert second.uploaded is False
    assert conn.execute("SELECT COUNT(*) FROM track_locations WHERE kind='remote'").fetchone() == (1,)


def test_push_then_delete_fails_loudly_on_a_missing_produced_file(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "pinned", asset_kind="stem_bundle")
    with pytest.raises(hydration.HydrationError):
        hydration.apply_policy_after_produce(
            conn,
            fake_s3,
            cfg,
            stable_id="t1",
            machine_id="m1",
            local_path=tmp_path / "never-written.zip",
            asset_kind="stem_bundle",
        )
