"""HTTP twins of the CloudSync operator CLI (plan W4): sync, fleet, grant.

Every test drives the real webui app (``create_app``) over the real ASGI
stack, against the real hub fixtures in ``conftest.py`` -- the live uvicorn
hub where a request has to cross a socket. Nothing is patched.

Regression one-liners:
  - [if] POST /sync skips the maintenance.sync journal [then] /status misses it, [else stop]
  - [if] POST /sync to a dead hub is not 502 plus an error entry [then] broken, [else stop]
  - [if] GET /fleet differs from `fleet --json` in any key or value [then] broken, [else stop]
  - [if] a spoke (MDT_IS_HUB unset) can mint a grant [then] broken, [else stop]
  - [if] an unknown owner email gets a grant or a grant row [then] broken, [else stop]
  - [if] an HTTP-minted grant does not redeem via the enroll CLI [then] broken, [else stop]
  - [if] the grant token reaches any log record [then] broken, [else stop]
  - [if] a non-loopback, share or Tailscale Serve caller gets in [then] broken, [else stop]
  - [if] a loopback peer with a rebound Host or an X-Forwarded-For gets in [then] broken
  - [if] a held run lock or a digest mismatch is not a declared 409 [then] broken
  - [if] Sync now runs while a scheduler round holds the data dir [then] broken, [else stop]
  - [if] a refused PUT /cloudsync/config writes the config file [then] broken, [else stop]
  - [if] loopback POST starts hash backfill [then] GET reports progress via run_for_hub_backfill, [else stop]
  - [if] no local audio for hub pending [then] POST is refused not success, [else stop]
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.sync_hub.single_flight import sync_flock_for, sync_lock_for
from apps.webui.server.local_operator import is_loopback_ip
from apps.webui.server.share_gate import AUTH_TOKEN, ShareConfig
from tests.cloudsync.cloudsync_ops_support import (
    LOOPBACK_BASE_URL,
    LOOPBACK_CLIENT,
    _hub_track_title,
    _mint_over_http,
    ops_client,
)
from tests.cloudsync.conftest import ENROLL_OWNER_EMAIL, free_port
from tests.cloudsync.enrollment_helpers import read_hub
from tests.cloudsync.test_hub_sync import _DEV_A, _T0, _insert_track, _open

pytestmark = pytest.mark.requirement("CAT-04")

__all__ = [
    "LOOPBACK_BASE_URL",
    "LOOPBACK_CLIENT",
    "_hub_track_title",
    "_mint_over_http",
    "ops_client",
]

SHARE_HOST: str = "share.example.test"
SHARE_TOKEN: str = "share-token-for-tests"


# ----- POST /sync ----------------------------------------------------------


def test_post_sync_journals_a_result_that_status_shows(
    enroll_live_hub: str, enroll_hub_dir: Path, enroll_spoke_dir: Path
) -> None:
    """if POST /sync does not run a real round trip journaled for GET /status then broken"""
    conn = _open(enroll_spoke_dir)
    try:
        _insert_track(conn, "trk-1", title="one", updated_at=_T0, origin=_DEV_A)
    finally:
        conn.close()

    with ops_client(enroll_spoke_dir) as http:
        before = http.get("/api/v1/cloudsync/status").json()
        response = http.post(
            "/api/v1/cloudsync/sync",
            json={"hub_url": enroll_live_hub, "name": "spoke-a"},
        )
        after = http.get("/api/v1/cloudsync/status").json()

    assert before["recent_results"] == [], "control: the journal starts empty"
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 1 and body["pushed"] == 1
    assert body["digest_inconclusive"] is False
    assert _hub_track_title(enroll_hub_dir, "trk-1") == "one", "the HTTP sync did not reach the hub"
    assert after["last_result"]["status"] == "ok"
    newest = after["recent_results"][0]
    assert (newest["pushed"], newest["pulled"]) == (body["pushed"], body["pulled"])
    assert len(after["recent_results"]) == 1


@pytest.mark.requirement("FBSYNC-4978")
def test_post_sync_wire_version_409_is_refused_not_unreachable(
    enroll_spoke_dir: Path,
) -> None:
    """[if] hub hello is wire 409 [then] ops sync is CLOUDSYNC_SYNC_REFUSED, [else stop]."""
    from tests.cloudsync.wire_mismatch_hub import serve_wire_mismatch_hub

    for mismatch_url in serve_wire_mismatch_hub():
        with ops_client(enroll_spoke_dir) as http:
            response = http.post("/api/v1/cloudsync/sync", json={"hub_url": mismatch_url})
            status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_SYNC_REFUSED"
    assert "SYNC_WIRE_VERSION" in response.json()["detail"]["message"]
    assert status["last_result"]["status"] == "error"
    assert status["update_required"] is not None
    assert status["update_required"]["code"] == "SYNC_WIRE_VERSION"


def test_post_sync_to_an_unreachable_hub_is_502_and_journaled_as_error(
    enroll_spoke_dir: Path,
) -> None:
    """if a sync against a dead hub is not a declared 502 with an error journal entry then broken"""
    dead_hub = f"http://127.0.0.1:{free_port()}"
    with ops_client(enroll_spoke_dir) as http:
        response = http.post("/api/v1/cloudsync/sync", json={"hub_url": dead_hub})
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 502, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_HUB_UNREACHABLE"
    assert status["last_result"]["status"] == "error"


def test_post_sync_maps_a_declared_refusal_to_409_and_journals_it(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """if run_sync's declared refusal (a real digest mismatch) is not a journaled 409 then broken"""
    conn = _open(enroll_spoke_dir)
    try:
        _insert_track(conn, "trk-1", title="one", updated_at=_T0, origin=_DEV_A)
    finally:
        conn.close()

    with ops_client(enroll_spoke_dir) as http:
        first = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub})
        conn = _open(enroll_spoke_dir)
        try:
            # A raw write bypasses the stamp helper, so the push cannot see it
            # and the digest compare is the backstop that has to fire.
            conn.execute("UPDATE tracks SET title = ? WHERE stable_id = ?", ("bypassed", "trk-1"))
        finally:
            conn.close()
        refused = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub})
        status = http.get("/api/v1/cloudsync/status").json()

    assert first.status_code == 200, "control: the first round is clean"
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == "CLOUDSYNC_SYNC_REFUSED"
    assert detail["message"].startswith("SyncDigestMismatch")
    assert [entry["status"] for entry in status["recent_results"]] == ["error", "ok"]


def test_post_sync_returns_409_when_gig_posture(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """[if] app_posture is gig [then] POST /sync returns 409 CLOUDSYNC_SYNC_DEFERRED."""
    prefs_dir = enroll_spoke_dir / "state"
    prefs_dir.mkdir(parents=True, exist_ok=True)
    (prefs_dir / "ui-prefs.json").write_text('{"app_posture": "gig"}', encoding="utf-8")

    with ops_client(enroll_spoke_dir) as http:
        response = http.post(
            "/api/v1/cloudsync/sync",
            json={"hub_url": enroll_live_hub, "force": False},
        )
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "CLOUDSYNC_SYNC_DEFERRED"
    assert "gig_posture" in detail["message"]
    assert status["recent_results"] == []


def test_post_sync_force_true_completes_under_gig_posture(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """[if] force=true under gig posture [then] POST /sync completes and journals."""
    prefs_dir = enroll_spoke_dir / "state"
    prefs_dir.mkdir(parents=True, exist_ok=True)
    (prefs_dir / "ui-prefs.json").write_text('{"app_posture": "gig"}', encoding="utf-8")

    with ops_client(enroll_spoke_dir) as http:
        response = http.post(
            "/api/v1/cloudsync/sync",
            json={"hub_url": enroll_live_hub, "force": True},
        )
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 200, response.text
    assert len(status["recent_results"]) == 1
    assert status["last_result"]["status"] in {"ok", "inconclusive"}
    assert "forced override accepted" in status["last_result"]["message"]


def test_post_sync_force_true_still_busy_when_lock_held(enroll_spoke_dir: Path) -> None:
    """[if] force=true while sync lock is held [then] 409 CLOUDSYNC_SYNC_IN_PROGRESS,
    journaled as one deferred forced-override-rejected row (#15349)."""
    lock = sync_lock_for(enroll_spoke_dir)
    with ops_client(enroll_spoke_dir) as http:
        assert lock.acquire(blocking=False), "control: nothing else holds the lock"
        try:
            response = http.post(
                "/api/v1/cloudsync/sync",
                json={"hub_url": "http://127.0.0.1:9", "force": True},
            )
        finally:
            lock.release()
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_SYNC_IN_PROGRESS"
    _assert_one_forced_rejection(status)


def test_post_sync_is_409_not_500_when_a_standalone_cli_holds_the_flock(
    enroll_spoke_dir: Path,
) -> None:
    """[if] a standalone CLI process holds the cross-process sync flock when
    ``POST /sync`` calls in [then] the route answers 409 CLOUDSYNC_SYNC_IN_PROGRESS,
    not an uncaught 500 (Codex review, PR #3831, P2/NON-BLOCKING).

    Distinct from `test_post_sync_force_true_still_busy_when_lock_held`
    above: that test holds ``sync_lock_for`` (the IN-PROCESS lock
    ``_one_sync_at_a_time`` checks BEFORE ever calling ``maintenance.sync``)
    to prove the pre-check. This test leaves that in-process lock free and
    holds ONLY ``sync_flock_for`` (the cross-process ``fcntl.flock`` a
    standalone CLI in another process would hold), so the pre-check passes
    and ``maintenance.sync`` itself is the one that hits contention and
    raises ``SyncDeferredError`` -- proving the route's OWN try/except
    around that call, not the earlier gate.
    """
    with ops_client(enroll_spoke_dir) as http:
        with sync_flock_for(enroll_spoke_dir):
            response = http.post(
                "/api/v1/cloudsync/sync",
                json={"hub_url": "http://127.0.0.1:9", "force": True},
            )
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_SYNC_IN_PROGRESS"
    _assert_one_forced_rejection(status)


def _assert_one_forced_rejection(status: dict[str, Any]) -> None:
    """A forced attempt refused by single-flight leaves exactly one tagged deferred row."""
    assert len(status["recent_results"]) == 1
    row = status["recent_results"][0]
    assert row["status"] == "deferred"
    assert "forced override rejected: sync_in_progress" in row["message"]


def test_post_sync_force_true_refused_for_non_local_operator_leaves_journal_unchanged(
    enroll_live_hub: str,
    enroll_spoke_dir: Path,
) -> None:
    """[if] force=true lacks local-operator authority [then] 403 and journal unchanged, [else stop]."""
    with ops_client(enroll_spoke_dir) as http:
        baseline_sync = http.post(
            "/api/v1/cloudsync/sync",
            json={"hub_url": enroll_live_hub, "force": False},
        )
        before_status = http.get("/api/v1/cloudsync/status").json()

    assert baseline_sync.status_code == 200, baseline_sync.text
    assert before_status["recent_results"], "control: journal has a completed round"

    with ops_client(enroll_spoke_dir, client_addr=("203.0.113.7", 50123)) as http:
        refused = http.post(
            "/api/v1/cloudsync/sync",
            json={"hub_url": enroll_live_hub, "force": True},
        )
        after_status = http.get("/api/v1/cloudsync/status").json()

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "CLOUDSYNC_OPS_LOCAL_ONLY"
    assert after_status["recent_results"] == before_status["recent_results"]
    assert after_status.get("last_result") == before_status.get("last_result")


def test_post_sync_returns_409_when_deck_playing(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """[if] a deck is playing [then] POST /sync returns 409 CLOUDSYNC_SYNC_DEFERRED."""
    with ops_client(enroll_spoke_dir) as http:
        http.app.state.ui_mirror = {"decks": {"1": {"playing": True}}}
        http.app.state.machine_pressure = {"available": True}
        response = http.post("/api/v1/cloudsync/sync", json={"hub_url": enroll_live_hub})
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "CLOUDSYNC_SYNC_DEFERRED"
    assert "deck_playing" in detail["message"]
    assert status["recent_results"] == []


def test_post_sync_does_not_refuse_when_mirror_absent_and_prep(enroll_live_hub: str, enroll_spoke_dir: Path) -> None:
    """[if] prep posture and no mirror [then] POST /sync still runs."""
    with ops_client(enroll_spoke_dir) as http:
        assert getattr(http.app.state, "ui_mirror", None) is None
        response = http.post(
            "/api/v1/cloudsync/sync",
            json={"hub_url": enroll_live_hub, "name": "spoke-a"},
        )

    assert response.status_code == 200, response.text


def test_post_sync_refuses_a_second_run_in_the_same_process(enroll_spoke_dir: Path) -> None:
    """if a sync starts while the run lock is held, or that refusal is journaled, then broken"""
    lock = sync_lock_for(enroll_spoke_dir)
    with ops_client(enroll_spoke_dir) as http:
        assert lock.acquire(blocking=False), "control: nothing else holds the lock"
        try:
            response = http.post("/api/v1/cloudsync/sync", json={"hub_url": "http://127.0.0.1:9"})
        finally:
            lock.release()
        status = http.get("/api/v1/cloudsync/status").json()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_SYNC_IN_PROGRESS"
    assert status["recent_results"] == [], "refused before syncing, so nothing is journaled"


# ----- local-operator guard -------------------------------------------------

OPS_CALLS: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", "/api/v1/cloudsync/scheduler/resume-owed", None),
    (
        "POST",
        "/api/v1/cloudsync/hash-pending-backfill",
        {"live": False, "hub_url": "http://127.0.0.1:9"},
    ),
    ("GET", "/api/v1/cloudsync/hash-pending-backfill", None),
    ("POST", "/api/v1/cloudsync/sync", {"hub_url": "http://127.0.0.1:9", "force": True}),
    ("GET", "/api/v1/cloudsync/fleet", None),
    ("POST", "/api/v1/cloudsync/enrollment-grants", {"owner_email": ENROLL_OWNER_EMAIL}),
    # PUT repoints this machine's scheduler at a hub; GET discloses the hub URL.
    (
        "PUT",
        "/api/v1/cloudsync/config",
        {"enabled": True, "hub_url": "http://attacker.example:8686", "machine_name": None},
    ),
    ("GET", "/api/v1/cloudsync/config", None),
]


REBIND_HOST: str = "rebind.attacker.example:8686"

#: Requests from a LOOPBACK peer that the guard must still refuse.
LOOPBACK_REFUSALS: dict[str, dict[str, str]] = {
    "share host": {"host": SHARE_HOST, "authorization": f"Bearer {SHARE_TOKEN}"},
    "tailscale serve user": {"tailscale-user-login": "x@example.com"},
    "tailscale serve tagged (xff only)": {"x-forwarded-for": "203.0.113.7"},
    "rfc 7239 forwarded": {"forwarded": "for=203.0.113.7"},
    "dns rebinding": {
        "host": REBIND_HOST,
        "origin": f"http://{REBIND_HOST}",
        "sec-fetch-site": "same-origin",
    },
    "foreign origin": {"origin": "https://evil.example"},
    "null origin": {"origin": "null"},
    "cross-site fetch": {"sec-fetch-site": "cross-site"},
}

#: Loopback requests the operator really makes; each must NOT be refused.
LOOPBACK_CONTROLS: dict[str, dict[str, str]] = {
    "curl / agent": {},
    "sveltekit dev ui": {
        "host": "localhost:8686",
        "origin": "http://localhost:5173",
        "sec-fetch-site": "same-site",
    },
    "ipv6 loopback host": {"host": "[::1]:8686", "origin": "http://[::1]:8686"},
}


@pytest.mark.parametrize(("method", "path", "payload"), OPS_CALLS)
def test_operator_routes_refuse_callers_that_are_not_the_local_operator(
    enroll_hub_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    method: str,
    path: str,
    payload: dict[str, Any] | None,
) -> None:
    """if a remote, proxied, rebound, foreign-origin or cross-site caller gets in then broken"""
    monkeypatch.setenv("MDT_IS_HUB", "1")
    share = ShareConfig(host=SHARE_HOST, auth=AUTH_TOKEN, token=SHARE_TOKEN, read_only=False)
    refused: dict[str, Any] = {}
    allowed: dict[str, Any] = {}
    with ops_client(enroll_hub_dir, client_addr=("203.0.113.7", 50123)) as http:
        refused["tailnet peer"] = http.request(method, path, json=payload)
    with ops_client(enroll_hub_dir, client_addr=("::ffff:203.0.113.7", 50123)) as http:
        refused["ipv4-mapped tailnet peer"] = http.request(method, path, json=payload)
    with ops_client(enroll_hub_dir, client_addr=("::ffff:127.0.0.1", 50123)) as http:
        allowed["ipv4-mapped loopback peer"] = http.request(method, path, json=payload)
    with ops_client(enroll_hub_dir, share_config=share) as http:
        for label, headers in LOOPBACK_REFUSALS.items():
            refused[label] = http.request(method, path, json=payload, headers=headers)
        for label, headers in LOOPBACK_CONTROLS.items():
            allowed[label] = http.request(method, path, json=payload, headers=headers)

    assert {label: r.status_code for label, r in refused.items()} == dict.fromkeys(refused, 403)
    refused_codes = {
        "CLOUDSYNC_OPS_LOCAL_ONLY",
        "HOST_NOT_ALLOWED",
        "ORIGIN_NOT_ALLOWED",
    }

    def _refusal_code(response) -> str:
        body = response.json()
        if "detail" in body:
            return body["detail"]["code"]
        return body["code"]

    assert {_refusal_code(r) for r in refused.values()}.issubset(refused_codes)
    assert all(r.status_code != 403 for r in allowed.values()), {
        label: r.text for label, r in allowed.items() if r.status_code == 403
    }
    minted_by_controls = len(allowed) if path.endswith("/enrollment-grants") else 0
    assert len(read_hub(enroll_hub_dir, "enrollment_grants")) == minted_by_controls, (
        "the refused calls minted nothing; only the loopback controls did"
    )


@pytest.mark.parametrize(
    ("peer", "expected"),
    [
        ("127.0.0.1", True),
        ("127.0.0.2", True),
        ("::1", True),
        ("::ffff:127.0.0.1", True),
        ("localhost", False),
        ("203.0.113.7", False),
        ("::ffff:203.0.113.7", False),
        ("testclient", False),
        (None, False),
    ],
)
def test_loopback_peer_classification(peer: str | None, expected: bool) -> None:
    """if a peer address is misclassified as loopback or not then broken"""
    assert is_loopback_ip(peer) is expected
