"""Forced sync override outcomes are durable and attributable (#15349).

Drives the real webui app over ASGI against the real hub fixtures. The two
single-flight locks are the real ones; nothing is patched.

Regression one-liners:
  - [if] a forced sync override is rejected by hub policy [then] no tagged deferred row is broken, [else stop]
  - [if] a forced sync override is accepted [then] a row without the accepted tag is broken, [else stop]
  - [if] the audit query reads an override result [then] a wrong outcome or a tag on a normal row is broken, [else stop]
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from apps.sync_hub import status as sync_status
from apps.sync_hub.maintenance import FORCED_ACCEPTED_REASON
from apps.sync_hub.single_flight import sync_flock_for, sync_lock_for
from tests.cloudsync.cloudsync_ops_support import ops_client

pytestmark = pytest.mark.requirement("CLOUDSYNC-17161")

DEAD_HUB = "http://127.0.0.1:9"


def _hold_in_process_lock(data_dir: Path) -> AbstractContextManager[object]:
    return sync_lock_for(data_dir)


def _hold_cross_process_flock(data_dir: Path) -> AbstractContextManager[object]:
    return sync_flock_for(data_dir)


def _set_gig_posture(data_dir: Path) -> None:
    prefs_dir = data_dir / "state"
    prefs_dir.mkdir(parents=True, exist_ok=True)
    (prefs_dir / "ui-prefs.json").write_text('{"app_posture": "gig"}', encoding="utf-8")


def _post_forced_while_held(data_dir: Path, hold: Callable[[Path], AbstractContextManager[object]]) -> int:
    with ops_client(data_dir) as http, hold(data_dir):
        response = http.post("/api/v1/cloudsync/sync", json={"hub_url": DEAD_HUB, "force": True})
    assert response.json()["detail"]["code"] == "CLOUDSYNC_SYNC_IN_PROGRESS", response.text
    return response.status_code


@pytest.mark.parametrize("hold", [_hold_in_process_lock, _hold_cross_process_flock], ids=["lock", "flock"])
def test_forced_override_rejected_by_single_flight_is_journaled(
    enroll_spoke_dir: Path, hold: Callable[[Path], AbstractContextManager[object]]
) -> None:
    """[if] a forced sync override is rejected by hub policy [then] it is journaled as a tagged deferred row, [else stop]."""
    with ops_client(enroll_spoke_dir) as http, hold(enroll_spoke_dir):
        control = http.post("/api/v1/cloudsync/sync", json={"hub_url": DEAD_HUB, "force": False})
    assert control.status_code == 409, control.text
    assert sync_status.read_results(enroll_spoke_dir) == (), "control: a non-forced refusal is not journaled"

    assert _post_forced_while_held(enroll_spoke_dir, hold) == 409

    rows = sync_status.read_results(enroll_spoke_dir)
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "deferred"
    assert (row.pushed, row.pulled) == (0, 0)
    assert "sync_in_progress" in row.message
    assert sync_status.forced_override_outcome(row) == "rejected"


def test_forced_override_accepted_is_journaled(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """[if] a forced sync override is accepted [then] its journal row carries the accepted tag and reason, [else stop]."""
    with ops_client(enroll_spoke_dir) as http:
        control = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub})
        _set_gig_posture(enroll_spoke_dir)
        forced = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub, "force": True})

    assert control.status_code == 200, control.text
    assert forced.status_code == 200, forced.text
    newest, normal = sync_status.read_results(enroll_spoke_dir)
    assert sync_status.forced_override_outcome(normal) is None, "control: a normal round carries no tag"
    assert newest.status in {"ok", "inconclusive"}
    assert sync_status.forced_override_outcome(newest) == "accepted"
    assert FORCED_ACCEPTED_REASON in newest.message


def test_audit_query_reads_override_result_from_status_route_and_journal(
    enroll_live_hub: str, enroll_spoke_dir: Path
) -> None:
    """[if] the audit query reads an override result [then] it returns the outcome from route and file, [else stop]."""
    _post_forced_while_held(enroll_spoke_dir, _hold_in_process_lock)
    with ops_client(enroll_spoke_dir) as http:
        accepted = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub, "force": True})
        wire_rows = http.get("/api/v1/cloudsync/status").json()["recent_results"]
    assert accepted.status_code == 200, accepted.text

    from_wire = [sync_status.SyncResult.from_wire(row, source=Path("status")) for row in wire_rows]
    assert [sync_status.forced_override_outcome(row) for row in from_wire] == ["accepted", "rejected"]
    durable = sync_status.read_results(enroll_spoke_dir)
    assert [sync_status.forced_override_outcome(row) for row in durable] == ["accepted", "rejected"]

    plain_deferred = sync_status.SyncResult("2026-12-02T00:00:00Z", "deferred", "deferred: gig_posture", 0, 0)
    plain_ok = sync_status.SyncResult("2026-12-02T00:00:00Z", "ok", "sync ok", 1, 0)
    assert sync_status.forced_override_outcome(plain_deferred) is None
    assert sync_status.forced_override_outcome(plain_ok) is None
