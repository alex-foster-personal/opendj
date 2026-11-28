"""Scheduler contention and configuration guards for CloudSync operator routes.

- [if] sync work overlaps [then] scheduler guards refuse it, [else stop]
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from apps.sync_hub import client, maintenance
from apps.sync_hub import config as sync_config
from apps.sync_hub.scheduler import CloudSyncScheduler
from apps.sync_hub.scheduler_owed import owed_path
from apps.sync_hub.single_flight import sync_flock_for, sync_lock_for
from tests.cloudsync.cloudsync_ops_support import ops_client
from tests.cloudsync.conftest import free_port

pytestmark = pytest.mark.requirement("CAT-04")


def test_sync_now_is_refused_while_a_scheduler_round_is_in_flight(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """if Sync now can run alongside a scheduler round on one state.db then broken"""
    round_entered, release_round = threading.Event(), threading.Event()

    def gated_sync(data_dir: Path, hub_url: str, name: str | None) -> client.SyncResult:
        round_entered.set()
        assert release_round.wait(timeout=30.0), "test never released the round"
        return maintenance.sync(data_dir, hub_url, name=name)

    scheduler = CloudSyncScheduler(enroll_spoke_dir, sync_fn=gated_sync, env={})
    outcome: dict[str, str] = {}
    worker = threading.Thread(target=lambda: outcome.update(round=scheduler.run_round(enroll_live_hub, "spoke-a")))
    worker.start()
    try:
        assert round_entered.wait(timeout=30.0), "control: the scheduler round started"
        with ops_client(enroll_spoke_dir) as http:
            during = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub})
    finally:
        release_round.set()
        worker.join(timeout=30.0)
    with ops_client(enroll_spoke_dir) as http:
        after = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub})

    assert during.status_code == 409, during.text
    assert during.json()["detail"]["code"] == "CLOUDSYNC_SYNC_IN_PROGRESS"
    assert outcome == {"round": "ok"}, "control: the held round itself completed"
    assert after.status_code == 200, f"control: the lock is released after the round: {after.text}"


def test_a_scheduler_round_is_busy_while_the_sync_lock_is_held(enroll_spoke_dir: Path) -> None:
    """if a scheduler round ignores the lock Sync now holds then broken"""
    calls: list[str] = []

    def recording_sync(data_dir: Path, hub_url: str, name: str | None) -> client.SyncResult:
        calls.append(hub_url)
        return maintenance.sync(data_dir, hub_url, name=name)

    scheduler = CloudSyncScheduler(enroll_spoke_dir, sync_fn=recording_sync, env={})
    lock = sync_lock_for(enroll_spoke_dir)
    assert lock.acquire(blocking=False), "control: nothing else holds the lock"
    try:
        held = scheduler.run_round(f"http://127.0.0.1:{free_port()}", None)
    finally:
        lock.release()
    released = scheduler.run_round(f"http://127.0.0.1:{free_port()}", None)

    assert held == "busy"
    assert released == "error", "control: with the lock free the round runs (a dead hub errors)"
    assert len(calls) == 1, "only the unlocked round reached the sync"


def test_a_scheduler_round_is_busy_when_a_standalone_cli_holds_the_flock(
    enroll_spoke_dir: Path,
) -> None:
    """[if] a standalone CLI process holds the cross-process sync flock while
    a scheduler round starts [then] the round outcome is "busy" without
    growing the failure backoff, not "error" (Codex review, PR #3831,
    P2/NON-BLOCKING).

    Distinct from `test_a_scheduler_round_is_busy_while_the_sync_lock_is_held`
    above: that test holds ``sync_lock_for`` (the scheduler's own IN-PROCESS
    round lock, checked by ``run_round`` BEFORE ``_sync_once`` is ever
    called). This test leaves that lock free and holds ONLY
    ``single_flight.sync_flock_for`` (the cross-process ``fcntl.flock`` a
    standalone CLI in another process would hold), so ``run_round`` proceeds
    into ``_sync_once`` -- the real ``maintenance.sync`` (the scheduler's own
    default ``sync_fn``, unmocked) is the one that hits the contention, which
    is the code path this fix targets.
    """
    scheduler = CloudSyncScheduler(enroll_spoke_dir, env={})
    with sync_flock_for(enroll_spoke_dir):
        outcome = scheduler.run_round(f"http://127.0.0.1:{free_port()}", None)

    assert outcome == "busy"
    assert scheduler.busy_refusals == 1
    assert scheduler.consecutive_failures == 0, "an expected flock busy-skip must not grow the failure backoff"


def test_a_refused_config_put_writes_nothing(enroll_spoke_dir: Path) -> None:
    """if a tailnet peer's PUT /cloudsync/config reaches the file then broken"""
    body = {"enabled": True, "hub_url": "http://attacker.example:8686", "machine_name": None}
    with ops_client(enroll_spoke_dir, client_addr=("203.0.113.7", 50123)) as http:
        refused = http.put("/api/v1/cloudsync/config", json=body)
    stored_after_refusal = sync_config.read_config(enroll_spoke_dir)
    with ops_client(enroll_spoke_dir) as http:
        allowed = http.put("/api/v1/cloudsync/config", json=body)

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "CLOUDSYNC_OPS_LOCAL_ONLY"
    assert stored_after_refusal is None
    assert allowed.status_code == 200, f"control: the loopback operator can write: {allowed.text}"
    assert sync_config.read_config(enroll_spoke_dir) == sync_config.CloudSyncConfig(**body)


@pytest.mark.requirement("CLOUDSYNC-09")
def test_post_scheduler_resume_owed_creates_marker(enroll_spoke_dir: Path) -> None:
    """if POST /scheduler/resume-owed does not mark owed [then] broken."""
    with ops_client(enroll_spoke_dir) as http:
        response = http.post("/api/v1/cloudsync/scheduler/resume-owed")
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True}
    assert owed_path(enroll_spoke_dir).is_file()
