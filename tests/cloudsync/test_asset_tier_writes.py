"""R2 asset tier: hydration write-path regressions (ADR 06).

Download hydration pool tests (CLOUDSYNC-09) live in the same file because they
share ``InMemoryAssetS3`` fixtures from ``conftest.py``.

Split out of ``test_asset_tier.py`` (round 4 quality-gate ratchet: that file
crossed 1070 lines, well past the 600-line "too long to hold in your head"
gate). Push-then-delete cases live in
:mod:`tests.cloudsync.test_asset_tier_push_then_delete` (issue #11063).

Same contract, same fixtures (``tests/cloudsync/conftest.py``), same
helpers -- imported from ``test_asset_tier`` rather than duplicated so the two
files cannot drift on what a seeded track/policy/pin looks like.

Contract under test: ``private-path-redacted`` over the v6 policy
tables of ``private-path-redacted``. Acceptance criteria, one
assertion block each:

- if push-then-delete removes a local file whose upload did not land, the
  one irreversible step in the write path is unguarded -- broken.
- if a hydrated remote row is invisible to the machine that hydrated it, or
  never reaches ``local_changelog``, round 2 finding N1b is back -- broken.
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from apps.cloud import asset_store, hydration, hydration_pool, transfer_status
from apps.cloud.config import CloudConfig
from apps.shared.state import locations as state_locations
from apps.shared.state import sync_stamp

from .conftest import InMemoryAssetS3
from .test_asset_tier import (
    _seed_local_location,
    _seed_machine,
    _seed_policy,
    _seed_track,
    _sha,
    _write,
)
from .test_asset_tier_writes_support import (
    _ObservingDownloadS3,
    _ObservingTransferS3,
    _changelog,
)

pytestmark = pytest.mark.requirement("CAT-04")


# --- upload/download progress ------------------------------------------------


@pytest.mark.requirement("LIBUX-13")
def test_real_hydration_upload_publishes_byte_progress_and_clears_terminally(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    tmp_path: Path,
) -> None:
    """[if] real upload bytes move [then] TrackTable can read exact progress.

    [if] the production operation returns [then] the in-process entry is gone
    [else stop]: a stale full bar must never masquerade as active transfer.
    """
    stable_id = "t-progress"
    body = b"genuine-upload-bytes"
    s3 = _ObservingTransferS3(stable_id)
    _seed_track(conn, stable_id)
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "pinned", asset_kind="audio")

    hydration.apply_policy_after_produce(
        conn,
        s3,
        cfg,
        stable_id=stable_id,
        machine_id="m1",
        local_path=_write(tmp_path / "out" / "track.flac", body),
        asset_kind="audio",
    )

    assert [(item.direction, item.bytes_total) for item in s3.snapshots] == [
        ("upload", len(body)) for _ in s3.snapshots
    ]
    transferred = [item.bytes_transferred for item in s3.snapshots]
    assert transferred[0] == 0
    assert transferred[-1] == len(body)
    assert transferred == sorted(transferred)
    assert transfer_status.transfer_for(stable_id) is None


@pytest.mark.requirement("CLOUDSYNC-09")
@pytest.mark.requirement("LIBUX-13")
def test_real_hydration_download_publishes_byte_progress_and_clears_terminally(
    cfg: CloudConfig,
    tmp_path: Path,
) -> None:
    """[if] real download bytes move [then] TrackTable can read exact progress.

    [if] the production operation returns [then] the in-process entry is gone
    [else stop]: a stale full bar must never masquerade as active transfer.
    """
    stable_id = "t-download-progress"
    body = b"genuine-download-bytes"
    s3 = _ObservingDownloadS3(stable_id, body, cfg.audio_bucket)
    digest = hashlib.sha256(body).hexdigest()
    dest = tmp_path / "cache" / digest

    hydration.fetch_asset_for_hydration(
        cfg,
        s3,
        digest,
        dest,
        stable_id=stable_id,
        bytes_total=len(body),
    )

    assert [(item.direction, item.bytes_total) for item in s3.snapshots] == [
        ("download", len(body)) for _ in s3.snapshots
    ]
    transferred = [item.bytes_transferred for item in s3.snapshots]
    assert transferred[0] == 0
    assert transferred == sorted(transferred)
    assert transfer_status.transfer_for(stable_id) is None
    assert dest.read_bytes() == body


@pytest.mark.requirement("CLOUDSYNC-09")
def test_concurrent_downloads_respect_pool_cap(
    cfg: CloudConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] cap is 2 [then] a third fetch blocks until a slot frees."""
    monkeypatch.setenv(hydration_pool.ENV_HYDRATION_MAX_CONCURRENT, "2")
    hydration_pool.reset_for_tests()
    body = b"concurrent-download-bytes"
    digest = hashlib.sha256(body).hexdigest()
    key = asset_store.asset_object_key(digest)
    release = threading.Event()
    entered_count = 0
    count_lock = threading.Lock()

    class _SlowDownloadS3(InMemoryAssetS3):
        def get_object(self, bucket: str, key: str):
            nonlocal entered_count
            with count_lock:
                entered_count += 1
            release.wait(timeout=5.0)
            return super().get_object(bucket, key)

    s3 = _SlowDownloadS3()
    s3.store[(cfg.audio_bucket, key)] = (body, s3._etag(body))

    def _fetch(idx: int) -> None:
        asset_store.fetch_asset(cfg, s3, digest, tmp_path / f"dest-{idx}")

    threads = [threading.Thread(target=_fetch, args=(i,)) for i in range(3)]
    for t in threads:
        t.start()
    for _ in range(50):
        if entered_count >= 2:
            break
        time.sleep(0.01)
    assert entered_count == 2
    assert hydration_pool.in_flight() == 2

    release.set()
    for t in threads:
        t.join(timeout=5.0)
    hydration_pool.reset_for_tests()


@pytest.mark.requirement("CLOUDSYNC-10")
def test_run_hydrate_job_downloads_into_cache(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
) -> None:
    stable_id = "c" * 40
    machine_id = "m1"
    body = b"believed-state-bytes"
    digest = _sha(body)
    _seed_track(conn, stable_id, content_hash=digest)
    _seed_machine(conn, machine_id)
    _seed_policy(conn, "m1", "stream")
    key = asset_store.asset_object_key(digest)
    fake_s3.store[(cfg.audio_bucket, key)] = (body, fake_s3._etag(body))
    data_dir = tmp_path / "data"
    hydration.run_hydrate_job(
        conn,
        cfg,
        fake_s3,
        stable_id=stable_id,
        asset_kind="audio",
        machine_id=machine_id,
        data_dir=data_dir,
    )
    cached = data_dir / "state" / "audio-cache" / digest[:2] / digest
    assert cached.is_file()
    assert cached.read_bytes() == body


def test_produced_asset_becomes_a_cache_hit_on_the_next_read(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    """End-to-end: write path feeds the read path without a download."""
    body = b"produced stems"
    cache_dir = tmp_path / "cache"
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "cached", asset_kind="audio")

    hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=_write(tmp_path / "out" / "song.flac", body),
        asset_kind="audio",
        cache_dir=cache_dir,
    )
    source = hydration.resolve_playback_source(conn, "t1", "m1", asset_kind="audio", cache_dir=cache_dir, cfg=cfg)
    assert source.origin == "cache"
    assert source.content_hash == _sha(body)
    assert source.path is not None and source.path.read_bytes() == body


# --- round 2 finding N1b: hydration must stamp, log and stay in its lane ---


def test_a_hydrated_remote_row_is_visible_to_the_machine_that_hydrated_it(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    """Round 2 finding N1b, reproduced as a permanent regression.

    The row used to be written with machine_id NULL, so it was invisible to
    every machine-scoped read:

      [observed] b2 hydrated row: ('9bd3fb3b...', None, 'assets/audio/ab/...')
      [observed] b2 locations.list_locations sees: 0 rows

    A track the daemon had just hydrated from R2 did not register as present
    on the machine that hydrated it, and only the next open_rw backfill
    rescued it -- which a long-lived daemon never performs.
    """
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "pinned", asset_kind="stem_bundle")

    hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=_write(tmp_path / "out" / "bundle.zip", b"produced stems"),
        asset_kind="stem_bundle",
    )

    rows = state_locations.list_locations(conn, "t1", machine_id="m1")
    assert [loc.kind for loc in rows] == ["remote"]
    assert rows[0].machine_id == "m1"
    assert rows[0].available is True
    assert len(rows[0].location_id) == 32, "a uuid4 hex key, not a rowid"


def test_hydration_writes_reach_the_push_fence(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    """[observed] b2 local_changelog entries: 0 -- so the hub never saw it."""
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "cached", asset_kind="stem_bundle")
    produced = _write(tmp_path / "out" / "bundle.zip", b"produced stems")
    _seed_local_location(conn, "t1", produced, machine_id="m1")

    hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=produced,
        asset_kind="stem_bundle",
        cache_dir=tmp_path / "cache",
    )

    entries = _changelog(conn)
    assert entries, (
        "a track_locations write with no local_changelog entry is never "
        "offered to the hub, and the machine then fails its digest compare"
    )
    assert {table for table, _pk, _origin in entries} == {"track_locations"}
    assert {origin for _t, _pk, origin in entries} == {"m1"}

    logged_pks = {pk for _t, pk, _o in entries}
    stored_pks = {
        sync_stamp.encode_row_pk((str(row[0]),)) for row in conn.execute("SELECT location_id FROM track_locations")
    }
    assert stored_pks - logged_pks == set(), "every location row hydration touched must be named by the changelog"


def test_marking_a_local_copy_gone_does_not_touch_another_machines_row(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    """ADR 08 point 1, running backwards.

    The unscoped UPDATE this replaces flipped every machine's row for the
    same path to unavailable on the strength of a file deleted HERE. Two
    machines sharing a path is the normal case for a fleet on one NAS.
    """
    produced = _write(tmp_path / "out" / "bundle.zip", b"produced stems")
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_machine(conn, "m2")
    _seed_policy(conn, "m1", "stream", asset_kind="stem_bundle")
    _seed_local_location(conn, "t1", produced, machine_id="m1")
    _seed_local_location(conn, "t1", produced, machine_id="m2")

    hydration.apply_policy_after_produce(
        conn,
        fake_s3,
        cfg,
        stable_id="t1",
        machine_id="m1",
        local_path=produced,
        asset_kind="stem_bundle",
    )

    availability = dict(
        conn.execute(
            "SELECT machine_id, available FROM track_locations WHERE kind = 'local' AND stable_id = 't1'"
        ).fetchall()
    )
    assert availability == {"m1": 0, "m2": 1}, "deleting a file here says nothing about another machine's disk"


def test_re_pushing_the_same_object_reuses_its_location_row(
    conn: sqlite3.Connection,
    cfg: CloudConfig,
    fake_s3: InMemoryAssetS3,
    tmp_path: Path,
):
    """Round 1 finding 1's shape: a second id for one logical row wedges the
    push with a UNIQUE violation the hub can never retry past."""
    _seed_track(conn, "t1")
    _seed_machine(conn, "m1")
    _seed_policy(conn, "m1", "pinned", asset_kind="stem_bundle")
    for _attempt in range(2):
        hydration.apply_policy_after_produce(
            conn,
            fake_s3,
            cfg,
            stable_id="t1",
            machine_id="m1",
            local_path=_write(tmp_path / "out" / "bundle.zip", b"produced stems"),
            asset_kind="stem_bundle",
        )
    assert conn.execute("SELECT COUNT(*) FROM track_locations WHERE kind = 'remote'").fetchone()[0] == 1
