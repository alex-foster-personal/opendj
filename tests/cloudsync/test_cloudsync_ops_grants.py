"""Fleet, enrollment grant, and hash-pending backfill operator routes.

- [if] operator requests run [then] fleet grants and backfill match the CLI, [else stop]
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.shared.state import schema as state_schema
from apps.sync_hub import client, enrollment_credentials, maintenance
from tests.cloudsync.cloudsync_ops_support import _mint_over_http, ops_client
from tests.cloudsync.conftest import ENROLL_OWNER_EMAIL, ENROLL_OWNER_SUB, HELLO_PATH
from tests.cloudsync.enrollment_helpers import (
    http_enroll,
    machine_payload,
    mint_grant,
    owner_rows,
    read_hub,
)
from tests.cloudsync.enrollment_transport import TestClientTransport
from tests.cloudsync.test_hash_pending import _seed_pending_tracks
from tests.cloudsync.test_hub_sync import _open

pytestmark = pytest.mark.requirement("CAT-04")


def test_get_fleet_equals_the_cli_fleet_json(
    enroll_hub: TestClientTransport,
    enroll_hub_dir: Path,
    enroll_spoke_dir: Path,
    enroll_other_spoke_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """if GET /fleet and `fleet --json` differ in any key or value then broken"""
    enroll_hub.post(
        HELLO_PATH,
        {
            "machine": machine_payload(enroll_other_spoke_dir, name="never-enrolled"),
            "schema_version": state_schema.SCHEMA_VERSION,
            "machines": [],
        },
    )
    http_enroll(enroll_hub, enroll_spoke_dir, name="nucbox-wsl", token=mint_grant(enroll_hub_dir))

    with ops_client(enroll_hub_dir) as http:
        response = http.get("/api/v1/cloudsync/fleet")
    capsys.readouterr()
    assert maintenance.main(["fleet", "--data-dir", str(enroll_hub_dir), "--json"]) == 0
    cli_payload = json.loads(capsys.readouterr().out)

    assert response.status_code == 200, response.text
    assert cli_payload["owned"] == 1 and cli_payload["unowned"] >= 1, (
        "control: the readout under comparison must hold both states"
    )
    assert json.dumps(response.json(), sort_keys=True) == json.dumps(cli_payload, sort_keys=True)


# ----- POST /enrollment-grants ----------------------------------------------


def test_a_spoke_refuses_to_mint_a_grant(enroll_hub_dir: Path) -> None:
    """if a machine without MDT_IS_HUB=1 can mint a grant over HTTP then broken"""
    response = _mint_over_http(enroll_hub_dir)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_NOT_A_HUB"
    assert read_hub(enroll_hub_dir, "enrollment_grants") == []


def test_an_unreadable_hub_flag_is_a_declared_500(enroll_hub_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """if MDT_IS_HUB=yes is read as hub or spoke instead of a declared 500 then broken"""
    monkeypatch.setenv("MDT_IS_HUB", "yes")
    response = _mint_over_http(enroll_hub_dir)

    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_HUB_FLAG_INVALID"
    assert read_hub(enroll_hub_dir, "enrollment_grants") == []


def test_an_unknown_owner_gets_no_grant(enroll_hub_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """if a grant can be minted for an email with no users row on the hub then broken"""
    monkeypatch.setenv("MDT_IS_HUB", "1")
    response = _mint_over_http(enroll_hub_dir, "nobody@example.com")

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_GRANT_OWNER_UNKNOWN"
    assert read_hub(enroll_hub_dir, "enrollment_grants") == []


def test_a_grant_minted_over_http_redeems_through_the_enroll_cli(
    enroll_live_hub: str,
    enroll_hub_dir: Path,
    enroll_spoke_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """if an HTTP-minted grant does not enroll a machine through the real enroll CLI then broken"""
    monkeypatch.setenv("MDT_IS_HUB", "1")
    response = _mint_over_http(enroll_hub_dir)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    token = response.json()["token"]
    stored = read_hub(enroll_hub_dir, "enrollment_grants")
    assert [row["grant_token_sha256"] for row in stored] == [enrollment_credentials.hash_grant_token(token)], (
        "only the hash is stored, and it is this token's"
    )

    monkeypatch.delenv("MDT_IS_HUB")  # the joining machine is a spoke
    grant_file = tmp_path / "grant.txt"
    grant_file.write_text(token, encoding="utf-8")
    capsys.readouterr()
    code = maintenance.main(
        [
            "enroll",
            "--data-dir",
            str(enroll_spoke_dir),
            "--hub",
            enroll_live_hub,
            "--name",
            "nucbox-wsl",
            "--grant-file",
            str(grant_file),
        ]
    )

    assert code == 0
    assert capsys.readouterr().out.startswith("enrolled nucbox-wsl")
    owners = owner_rows(enroll_hub_dir)
    assert [(row["google_sub"], row["enrolled_via"]) for row in owners] == [(ENROLL_OWNER_SUB, "grant")]


def test_the_grant_token_is_never_logged(
    enroll_hub_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """if the raw grant token reaches any log record then broken"""
    monkeypatch.setenv("MDT_IS_HUB", "1")
    caplog.set_level(logging.DEBUG)
    response = _mint_over_http(enroll_hub_dir)
    token = response.json()["token"]

    assert f"minted enrollment grant for {ENROLL_OWNER_EMAIL}" in caplog.text, (
        "control: the capture sees this route's own audit line"
    )
    assert token not in caplog.text


def test_post_hash_pending_backfill_runs_and_get_reports_progress(
    enroll_live_hub: str,
    enroll_hub_dir: Path,
    enroll_spoke_dir: Path,
    enroll_hub: TestClientTransport,
    tmp_path: Path,
) -> None:
    """[if] loopback POST starts backfill [then] GET progress tracks run_for_hub_backfill, [else stop]."""
    conn = state_db.open_rw(client.state_db_path(enroll_spoke_dir), apply_schema=True)
    try:
        _seed_pending_tracks(conn, 20)
        conn.commit()
    finally:
        conn.close()
    client.run_sync(enroll_spoke_dir, enroll_live_hub, transport=enroll_hub, name="spoke")

    import wave

    wav_path = tmp_path / "one.wav"
    with wave.open(str(wav_path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(44100)
        fh.writeframes(b"\x00\x00" * 4410)
    conn = _open(enroll_spoke_dir)
    try:
        conn.execute(
            "UPDATE tracks SET file_path = ? WHERE stable_id = ?",
            (str(wav_path), "trk-pending-00000"),
        )
        conn.commit()
    finally:
        conn.close()

    with ops_client(enroll_spoke_dir) as http:
        start = http.post(
            "/api/v1/cloudsync/hash-pending-backfill",
            json={"live": True, "hub_url": enroll_live_hub, "limit": 5},
        )
        assert start.status_code == 200, start.text
        assert start.json()["state"] in {"running", "done"}
        last = start.json()
        for _ in range(50):
            poll = http.get("/api/v1/cloudsync/hash-pending-backfill")
            assert poll.status_code == 200, poll.text
            last = poll.json()
            if last["state"] in {"done", "error"}:
                break
            time.sleep(0.05)

    assert last["state"] == "done"
    assert last["hashed"] >= 1
    assert last["processed"] == last["total"]


def test_post_hash_pending_backfill_refuses_when_no_local_audio(
    enroll_live_hub: str,
    enroll_spoke_dir: Path,
    enroll_hub: TestClientTransport,
) -> None:
    """[if] no pending audio resolves locally [then] POST refuses not fake success, [else stop]."""
    conn = state_db.open_rw(client.state_db_path(enroll_spoke_dir), apply_schema=True)
    try:
        _seed_pending_tracks(conn, 10)
        conn.commit()
    finally:
        conn.close()
    client.run_sync(enroll_spoke_dir, enroll_live_hub, transport=enroll_hub, name="spoke")

    with ops_client(enroll_spoke_dir) as http:
        response = http.post(
            "/api/v1/cloudsync/hash-pending-backfill",
            json={"live": False, "hub_url": enroll_live_hub},
        )

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "CLOUDSYNC_HASH_BACKFILL_NO_AUDIO"
