"""Real hub/spoke regressions for legacy rows omitted from the changelog."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from apps.sync_hub import engine, protocol
from tests.cloudsync.enrollment_transport import TestClientTransport
from tests.cloudsync.test_hub_sync import _DEV_A, _T1, _open, _seed_common_track, _sync


@pytest.fixture(autouse=True)
def _no_hub_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not inherit the operator's hub role in disposable spoke databases."""
    monkeypatch.delenv("MDT_IS_HUB", raising=False)


def _legacy_lyrics(data_dir: Path, count: int = 2) -> None:
    with _open(data_dir) as conn:
        for index in range(count):
            conn.execute(
                "INSERT INTO lyric_verdict "
                "(stable_id, verdict, pipeline_version, computed_at, updated_at, origin_device_id) "
                "VALUES (?, 'vocal', 'v1', ?, ?, ?)",
                (f"trk-{index}", _T1, _T1, _DEV_A),
            )


def _lyrics(data_dir: Path) -> list[tuple]:
    with _open(data_dir) as conn:
        return conn.execute("SELECT * FROM lyric_verdict ORDER BY stable_id").fetchall()


@pytest.mark.requirement("CLOUDSYNC-04")
def test_legacy_rows_recover_once(hub: TestClientTransport, spoke_a: Path, hub_dir: Path) -> None:
    """[if] unlogged rows exist only locally [then] one sync converges, [else stop]."""
    for index in range(2):
        _seed_common_track((spoke_a,), f"trk-{index}")
    initial = _sync(spoke_a, hub, "spoke-a")
    _legacy_lyrics(spoke_a)
    before = _lyrics(spoke_a)
    with _open(spoke_a) as conn:
        fence = engine.read_watermark(conn, initial.hub_machine_id).last_push_seq
    result = _sync(spoke_a, hub, "spoke-a")
    assert result.accepted == result.pushed == 2
    assert result.rounds == 2
    assert _lyrics(hub_dir) == _lyrics(spoke_a) == before
    with _open(spoke_a) as conn, _open(hub_dir) as remote:
        assert protocol.sync_digest(conn).overall == protocol.sync_digest(remote).overall
        assert engine.read_watermark(conn, result.hub_machine_id).last_push_seq == fence + 2
        seq = engine.local_seq(conn)
    again = _sync(spoke_a, hub, "spoke-a")
    assert (again.pushed, again.accepted, again.applied) == (0, 0, 0)
    assert _lyrics(spoke_a) == before
    with _open(spoke_a) as conn:
        assert engine.local_seq(conn) == seq


@pytest.mark.requirement("CLOUDSYNC-04")
def test_present_unlogged_keys_are_not_repaired(hub: TestClientTransport, spoke_a: Path, hub_dir: Path) -> None:
    """[if] an unlogged key exists on hub [then] recovery leaves it alone, [else stop]."""
    from apps.sync_hub import client

    for index in range(2):
        _seed_common_track((spoke_a,), f"trk-{index}")
    _legacy_lyrics(spoke_a)
    _sync(spoke_a, hub, "spoke-a")
    with _open(spoke_a) as conn:
        conn.execute("DELETE FROM local_changelog WHERE table_name = 'lyric_verdict'")
        conn.execute("UPDATE lyric_verdict SET pipeline_version = 'divergent' WHERE stable_id = 'trk-1'")
        seq = engine.local_seq(conn)
    before, remote = _lyrics(spoke_a), _lyrics(hub_dir)
    with pytest.raises(client.SyncDigestMismatch) as caught:
        _sync(spoke_a, hub, "spoke-a")
    assert caught.value.diff[0].pk == ("trk-1",)
    assert _lyrics(spoke_a) == before
    assert _lyrics(hub_dir) == remote
    with _open(spoke_a) as conn:
        assert engine.local_seq(conn) == seq
        assert not conn.execute("SELECT 1 FROM local_changelog WHERE table_name = 'lyric_verdict'").fetchall()


@pytest.mark.requirement("CLOUDSYNC-04")
def test_compound_tombstones_and_membership_bundle(hub: TestClientTransport, spoke_a: Path, hub_dir: Path) -> None:
    """[if] eligible compound keys lack logs [then] normal offers deliver them, [else stop]."""
    from tests.cloudsync.test_hub_sync import _T0

    _seed_common_track((spoke_a,), "trk-0")
    _sync(spoke_a, hub, "spoke-a")
    with _open(spoke_a) as conn:
        conn.execute(
            "INSERT INTO track_fields(stable_id, field_name, value_json, source, modified_at, "
            "updated_at, origin_device_id, deleted_at) VALUES ('trk-0', 'notes', '\"legacy\"', "
            "'manual', ?, ?, ?, ?)",
            (_T1, _T1, _DEV_A, _T1),
        )
        conn.execute(
            "INSERT INTO playlists(playlist_id, name, vendor, vendor_pl_id, created_at, "
            "updated_at, origin_device_id) VALUES ('legacy-pl', 'Legacy', 'open-dj', 'legacy-pl', ?, ?, ?)",
            (_T0, _T1, _DEV_A),
        )
        conn.execute(
            "INSERT INTO playlist_memberships(playlist_id, stable_id, position, updated_at, "
            "origin_device_id) VALUES ('legacy-pl', 'trk-0', 1, ?, ?)",
            (_T1, _DEV_A),
        )
    result = _sync(spoke_a, hub, "spoke-a")
    assert result.accepted == 2  # field + playlist bundle, never a standalone member
    with _open(spoke_a) as conn, _open(hub_dir) as remote:
        for table in ("track_fields", "playlists", "playlist_memberships"):
            assert (
                conn.execute(f"SELECT * FROM {table}").fetchall() == remote.execute(f"SELECT * FROM {table}").fetchall()
            )
        logged = conn.execute("SELECT table_name, row_pk FROM local_changelog WHERE table_name != 'tracks'").fetchall()
        assert sorted(logged) == [("playlists", '["legacy-pl"]'), ("track_fields", '["trk-0","notes"]')]
        assert protocol.sync_digest(conn).overall == protocol.sync_digest(remote).overall


@pytest.mark.requirement("CLOUDSYNC-04")
@pytest.mark.parametrize("truncated", [False, True])
def test_recovery_is_not_limited_to_sample_or_first_page(
    hub: TestClientTransport,
    spoke_a: Path,
    hub_dir: Path,
    truncated: bool,
) -> None:
    """[if] inventory spans pages and samples [then] every missing key arrives once, [else stop]."""
    from tests.cloudsync.test_hub_sync import _T0, _insert_track

    with _open(spoke_a) as conn:
        for index in range(513):
            _insert_track(conn, f"trk-{index}", title="Shared", updated_at=_T0, origin=_DEV_A)
    _legacy_lyrics(spoke_a, 501)
    _sync(spoke_a, hub, "spoke-a")
    with _open(spoke_a) as conn:
        for index in range(501, 513):
            conn.execute(
                "INSERT INTO lyric_verdict(stable_id, verdict, pipeline_version, computed_at, updated_at, "
                "origin_device_id) VALUES (?, 'vocal', 'v1', ?, ?, ?)",
                (f"trk-{index}", _T1, _T1, _DEV_A),
            )
    if truncated:
        from apps.sync_hub import client
        from apps.sync_hub.transport import SyncTransportError

        with _open(spoke_a) as conn:
            before_seq = engine.local_seq(conn)

        def truncate(payload: dict[str, Any]) -> None:
            assert len(payload["rows"]) == 500
            payload["next_cursor"] = None

        # Diagnosis consumes two real pages; truncate recovery's first page.
        wrapped = _InventoryPerturbation(hub, truncate, proof_read=3)
        with pytest.raises(SyncTransportError, match="incomplete recovery inventory"):
            client.run_sync(spoke_a, "http://hub.invalid", transport=wrapped, name="spoke-a")
        with _open(spoke_a) as conn:
            assert engine.local_seq(conn) == before_seq
            assert not conn.execute("SELECT 1 FROM local_changelog WHERE table_name = 'lyric_verdict'").fetchall()
        assert len(_lyrics(hub_dir)) == 501  # Includes existing keys beyond the truncated page.
        return
    result = _sync(spoke_a, hub, "spoke-a")
    assert result.accepted == result.pushed == 12
    assert _lyrics(hub_dir) == _lyrics(spoke_a)
    with _open(spoke_a) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM local_changelog WHERE table_name = 'lyric_verdict'").fetchone()[0] == 12
        )
    assert _sync(spoke_a, hub, "spoke-a").pushed == 0


@pytest.mark.requirement("CSSTATUS-09")
def test_mismatch_reports_committed_work_in_both_journals(
    hub: TestClientTransport,
    spoke_a: Path,
    spoke_b: Path,
    hub_dir: Path,
) -> None:
    """[if] verification fails after writes [then] journals retain committed counts, [else stop]."""
    from apps.sync_hub import client, health, maintenance, status
    from tests.cloudsync.test_hub_sync import _T2, _insert_track, _set_track_title

    _seed_common_track((spoke_a,), "trk-0")
    _seed_common_track((spoke_a,), "trk-1")
    initial = _sync(spoke_a, hub, "spoke-a")
    _sync(spoke_b, hub, "spoke-b")
    with _open(spoke_b) as conn:
        _set_track_title(conn, "trk-1", title="from peer", updated_at=_T2, origin=_DEV_A)
    _sync(spoke_b, hub, "spoke-b")
    with _open(spoke_a) as conn:
        _insert_track(conn, "normal-local", title="from local", updated_at=_T2, origin=_DEV_A)
        # Same-key silent corruption cannot be repaired by a missing-row proof.
        conn.execute("UPDATE tracks SET title = 'unresolved' WHERE stable_id = 'trk-0'")
    _legacy_lyrics(spoke_a)
    with pytest.raises(client.SyncDigestMismatch) as caught:
        maintenance.sync(spoke_a, "http://hub.invalid", transport=hub, name="spoke-a", force=True)
    progress = caught.value.progress
    assert progress is not None
    assert progress.hub_machine_id == initial.hub_machine_id
    assert progress.accepted == progress.pushed == 3  # initial normal push + two recovery rows
    assert progress.applied == progress.pulled == 4  # peer edit + normal push echo + two recovery echoes
    assert progress.rounds == 2
    assert "already committed" in str(caught.value)
    assert "did not undo" in str(caught.value)
    assert "re-offer attempted" in str(caught.value)
    assert "No repair attempted" not in str(caught.value)
    assert "tracks/trk-0" in str(caught.value)
    assert _lyrics(hub_dir) == _lyrics(spoke_a)
    with _open(hub_dir) as remote:
        assert remote.execute("SELECT title FROM tracks WHERE stable_id = 'normal-local'").fetchone()[0] == "from local"
    with _open(spoke_a) as conn:
        assert conn.execute("SELECT title FROM tracks WHERE stable_id = 'trk-1'").fetchone()[0] == "from peer"
        watermark = engine.read_watermark(conn, initial.hub_machine_id)
        assert (progress.last_push_seq, progress.last_pull_seq) == (watermark.last_push_seq, watermark.last_pull_seq)
    recent = status.read_results(spoke_a)[0]
    assert recent.status == "error"
    assert (recent.pushed, recent.pulled) == (progress.accepted, progress.pulled)
    run = health.read_run(spoke_a)
    assert run is not None and run.outcome == "digest_mismatch"
    assert (run.pushed, run.accepted, run.pulled, run.applied, run.rounds) == (
        progress.pushed,
        progress.accepted,
        progress.pulled,
        progress.applied,
        progress.rounds,
    )
    # No counts from this invocation may leak into the next one.
    with pytest.raises(client.SyncDigestMismatch) as again:
        _sync(spoke_a, hub, "spoke-a")
    assert again.value.progress is not None
    assert (again.value.progress.accepted, again.value.progress.applied) == (0, 0)


class _InventoryPerturbation:
    """Perturb a dependency response while all sync/merge/digest code stays real."""

    def __init__(
        self, real: TestClientTransport, action: Callable[[dict[str, Any]], None], *, proof_read: int = 2
    ) -> None:
        self.real = real
        self.action = action
        self.reads = 0
        self.proof_read = proof_read

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.real.post(path, payload)

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        payload = self.real.get(path, params)
        if path.endswith("/rows"):
            self.reads += 1
            # First inventory is diagnosis, second is the recovery proof.
            if self.reads == self.proof_read:
                self.action(payload)
        return payload


@pytest.mark.parametrize("change", ["malformed", "local", "hub"])
@pytest.mark.requirement("CLOUDSYNC-04")
def test_invalid_or_moving_inventory_cannot_queue(
    hub: TestClientTransport,
    spoke_a: Path,
    hub_dir: Path,
    change: str,
) -> None:
    """[if] an absence proof is invalid or moves [then] no row is queued, [else stop]."""
    from apps.sync_hub import client
    from apps.sync_hub.transport import SyncTransportError

    for index in range(2):
        _seed_common_track((spoke_a,), f"trk-{index}")
    _sync(spoke_a, hub, "spoke-a")
    _legacy_lyrics(spoke_a)
    with _open(spoke_a) as conn:
        seq = engine.local_seq(conn)

    def perturb(payload: dict[str, Any]) -> None:
        if change == "malformed":
            payload["rows"] = [None]
        else:
            data_dir = spoke_a if change == "local" else hub_dir
            with _open(data_dir) as conn:
                conn.execute("UPDATE tracks SET title = 'moved during proof' WHERE stable_id = 'trk-0'")

    wrapped = _InventoryPerturbation(hub, perturb)
    expected = SyncTransportError if change == "malformed" else client.SyncStillMoving
    with pytest.raises(expected):
        client.run_sync(spoke_a, "http://hub.invalid", transport=wrapped, name="spoke-a")
    with _open(spoke_a) as conn:
        assert engine.local_seq(conn) == seq
        assert not conn.execute("SELECT 1 FROM local_changelog WHERE table_name = 'lyric_verdict'").fetchall()
    assert not _lyrics(hub_dir)


@pytest.mark.requirement("CLOUDSYNC-04")
@pytest.mark.parametrize("existing_member", [False, True])
def test_existing_parent_is_requeued_for_unlogged_members(
    hub: TestClientTransport,
    spoke_a: Path,
    hub_dir: Path,
    existing_member: bool,
) -> None:
    """[if] an unchanged parent has unlogged members [then] its bundle completes, [else stop]."""
    from tests.cloudsync.test_hub_sync import _T0, _insert_playlist

    _seed_common_track((spoke_a,), "trk-0")
    _seed_common_track((spoke_a,), "trk-1")
    with _open(spoke_a) as conn:
        _insert_playlist(conn, "pl", name="Legacy", updated_at=_T0, origin=_DEV_A)
        if existing_member:
            conn.execute(
                "INSERT INTO playlist_memberships(playlist_id, stable_id, position, updated_at, origin_device_id) "
                "VALUES ('pl', 'trk-0', 1, ?, ?)",
                (_T0, _DEV_A),
            )
    _sync(spoke_a, hub, "spoke-a")
    with _open(spoke_a) as conn:
        # Parent has historical entries, but this member addition was never logged.
        before = conn.execute("SELECT * FROM playlists WHERE playlist_id = 'pl'").fetchall()
        conn.execute(
            "INSERT INTO playlist_memberships(playlist_id, stable_id, position, updated_at, origin_device_id) "
            "VALUES ('pl', 'trk-1', 2, ?, ?)",
            (_T1, _DEV_A),
        )
    result = _sync(spoke_a, hub, "spoke-a")
    assert result.accepted == 1
    with _open(spoke_a) as conn, _open(hub_dir) as remote:
        assert before == conn.execute("SELECT * FROM playlists WHERE playlist_id = 'pl'").fetchall()
        assert before == remote.execute("SELECT * FROM playlists WHERE playlist_id = 'pl'").fetchall()
        assert (
            conn.execute("SELECT * FROM playlist_memberships").fetchall()
            == remote.execute("SELECT * FROM playlist_memberships").fetchall()
        )
        assert protocol.sync_digest(conn).overall == protocol.sync_digest(remote).overall
        assert conn.execute("SELECT COUNT(*) FROM local_changelog WHERE table_name = 'playlists'").fetchone()[0] == 2
        assert not conn.execute("SELECT 1 FROM local_changelog WHERE table_name = 'playlist_memberships'").fetchall()
    assert _sync(spoke_a, hub, "spoke-a").pushed == 0


@pytest.mark.requirement("CLOUDSYNC-04")
@pytest.mark.parametrize("conflict", ["parent", "member", "removal"])
def test_bundle_completion_does_not_override_hub_values(
    hub: TestClientTransport, spoke_a: Path, hub_dir: Path, conflict: str
) -> None:
    """[if] an equal-stamp bundle conflicts [then] hub values stay unchanged, [else stop]."""
    from apps.sync_hub import client
    from tests.cloudsync.test_hub_sync import _T0, _insert_playlist

    for index in range(3):
        _seed_common_track((spoke_a,), f"trk-{index}")
    with _open(spoke_a) as conn:
        _insert_playlist(conn, "pl", name="Legacy", updated_at=_T0, origin=_DEV_A)
        for index in range(2):
            conn.execute(
                "INSERT INTO playlist_memberships(playlist_id, stable_id, position, updated_at, origin_device_id) "
                "VALUES ('pl', ?, ?, ?, ?)",
                (f"trk-{index}", index + 1, _T0, _DEV_A),
            )
    _sync(spoke_a, hub, "spoke-a")
    with _open(hub_dir) as conn:
        parent = conn.execute("SELECT * FROM playlists").fetchall()
        members = conn.execute("SELECT * FROM playlist_memberships ORDER BY position").fetchall()
    with _open(spoke_a) as conn:
        conn.execute(
            "INSERT INTO playlist_memberships(playlist_id, stable_id, position, updated_at, origin_device_id) "
            "VALUES ('pl', 'trk-2', 3, ?, ?)",
            (_T1, _DEV_A),
        )
        if conflict == "parent":
            conn.execute("UPDATE playlists SET name = 'conflict' WHERE playlist_id = 'pl'")
        elif conflict == "member":
            conn.execute("UPDATE playlist_memberships SET updated_at = ? WHERE position = 1", (_T1,))
        else:
            conn.execute("DELETE FROM playlist_memberships WHERE position = 1")
    with pytest.raises(client.SyncDigestMismatch):
        _sync(spoke_a, hub, "spoke-a")
    with _open(hub_dir) as conn:
        assert conn.execute("SELECT * FROM playlists").fetchall() == parent
        assert conn.execute("SELECT * FROM playlist_memberships ORDER BY position").fetchall() == members


@pytest.mark.requirement("CLOUDSYNC-04")
def test_recovery_leaves_held_rows_outside_offer(hub: TestClientTransport, spoke_a: Path, hub_dir: Path) -> None:
    """[if] a missing row is held for a bad stamp [then] recovery does not offer it, [else stop]."""
    for index in range(2):
        _seed_common_track((spoke_a,), f"trk-{index}")
    _sync(spoke_a, hub, "spoke-a")
    _legacy_lyrics(spoke_a)
    with _open(spoke_a) as conn:
        conn.execute(
            "INSERT INTO track_fields(stable_id, field_name, value_json, source, modified_at, "
            "updated_at, origin_device_id) VALUES ('trk-0', 'notes', '\"held\"', 'manual', ?, 'bad-stamp', ?)",
            (_T1, _DEV_A),
        )
    result = _sync(spoke_a, hub, "spoke-a")
    assert result.accepted == 2
    assert result.quarantined_rows > 0
    with _open(spoke_a) as conn, _open(hub_dir) as remote:
        assert not conn.execute("SELECT 1 FROM local_changelog WHERE table_name = 'track_fields'").fetchall()
        assert not remote.execute("SELECT 1 FROM track_fields").fetchall()
    assert _lyrics(hub_dir) == _lyrics(spoke_a)


@pytest.mark.requirement("CSSTATUS-09")
def test_budget_exhaustion_retains_queue_and_committed_progress(
    hub: TestClientTransport,
    spoke_a: Path,
    spoke_b: Path,
    hub_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] recovery exhausts its budget [then] progress and queued work survive, [else stop]."""
    from apps.sync_hub import client, client_orchestration, health, maintenance, status
    from tests.cloudsync.test_hub_sync import _T2, _set_track_title

    for index in range(2):
        _seed_common_track((spoke_a,), f"trk-{index}")
    initial = _sync(spoke_a, hub, "spoke-a")
    _sync(spoke_b, hub, "spoke-b")
    with _open(spoke_b) as conn:
        _set_track_title(conn, "trk-1", title="from peer", updated_at=_T2, origin=_DEV_A)
    _sync(spoke_b, hub, "spoke-b")
    with _open(spoke_a) as conn:
        _set_track_title(conn, "trk-0", title="from local", updated_at=_T2, origin=_DEV_A)
    _legacy_lyrics(spoke_a)
    with monkeypatch.context() as limited:
        limited.setattr(client_orchestration, "MAX_ROUNDS", 1)
        with pytest.raises(client.SyncStillMoving, match="round budget exhausted") as caught:
            maintenance.sync(spoke_a, "http://hub.invalid", transport=hub, name="spoke-a", force=True)
    progress = caught.value.progress
    assert progress is not None
    assert (progress.pushed, progress.accepted, progress.pulled, progress.applied, progress.rounds) == (1, 1, 2, 2, 1)
    assert "accepted pushes 1" in str(caught.value)
    assert "already committed" in str(caught.value) and "did not undo" in str(caught.value)
    with _open(spoke_a) as conn, _open(hub_dir) as remote:
        watermark = engine.read_watermark(conn, initial.hub_machine_id)
        assert (progress.last_push_seq, progress.last_pull_seq) == (watermark.last_push_seq, watermark.last_pull_seq)
        assert engine.local_seq(conn) == watermark.last_push_seq + 2
        assert (
            conn.execute("SELECT COUNT(*) FROM local_changelog WHERE table_name = 'lyric_verdict'").fetchone()[0] == 2
        )
        assert conn.execute("SELECT title FROM tracks WHERE stable_id = 'trk-1'").fetchone()[0] == "from peer"
        assert remote.execute("SELECT title FROM tracks WHERE stable_id = 'trk-0'").fetchone()[0] == "from local"
    assert not _lyrics(hub_dir)
    recent = status.read_results(spoke_a)[0]
    assert recent.status == "error" and (recent.pushed, recent.pulled) == (1, 2)
    run = health.read_run(spoke_a)
    assert run is not None and run.outcome == "still_moving"
    assert (run.pushed, run.accepted, run.pulled, run.applied, run.rounds) == (1, 1, 2, 2, 1)
    retry = _sync(spoke_a, hub, "spoke-a")
    assert retry.pushed == retry.accepted == 2
    assert _lyrics(spoke_a) == _lyrics(hub_dir)
    with _open(spoke_a) as conn, _open(hub_dir) as remote:
        assert protocol.sync_digest(conn).overall == protocol.sync_digest(remote).overall
    assert _sync(spoke_a, hub, "spoke-a").pushed == 0
