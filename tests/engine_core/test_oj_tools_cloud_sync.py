"""OJ's CloudSync tools against a real engine on loopback, over a temp data dir.

No network: the engine's scheduler stays off (``create_app`` default), the
state.db sits at ``<tmp>/data/state/state.db`` so the status route's data dir
and the pin route's machine id file are both under ``<tmp>/data``, and the
CloudSync env overrides are cleared for the module. The pin route needs this
machine registered, seeded with ``sync_stamp.ensure_local_machine`` as its
own writers do. Every request the engine serves is recorded by path.

[if] the cloud sync tools lose a pin, send a bad mode or start a sync [then] OJ cannot keep a playlist on a machine safely, [else stop].
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

import pytest
import uvicorn
from fastapi import Request, Response

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools import cloud_sync
from apps.shared.state import db as state_db
from apps.shared.state import sync_stamp
from apps.sync_hub import config as sync_config
from apps.sync_hub import status as sync_status
from apps.webui.server.app import create_app
from apps.webui.server.routes.cloudsync import SyncMode
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.engine_core.oj_tool_rig import SEED_TRACKS, SEEDED_AT, OjRig, seed_library
from tests.waits import start_uvicorn_in_thread

PLAYLIST_ID = "oj-pl-001"
PLAYLIST_NAME = "Laptop Crate"
LAST_MESSAGE = "pushed 3, pulled 1"
CLOUDSYNC_ENV: tuple[str, ...] = (sync_config.SCHEDULER_ENV, sync_config.ENDPOINT_ENV, sync_status.SIGNED_IN_AS_ENV)


@dataclass(frozen=True)
class SyncRig:
    """The running engine, the machine id it registered and every (method, path) it served."""

    rig: OjRig
    machine_id: str
    served: list[tuple[str, str]]


def _seed(db: Path) -> str:
    """The rig's library plus one playlist and this machine's row; answers the machine id."""
    seed_library(db, SEED_TRACKS)
    conn = state_db.open_rw(db, apply_schema=True)
    try:
        conn.execute(
            "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            (PLAYLIST_ID, PLAYLIST_NAME, "rekordbox", PLAYLIST_ID, SEEDED_AT, SEEDED_AT),
        )
        conn.execute(
            "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES (?,?,?)",
            (PLAYLIST_ID, SEED_TRACKS[0].stable_id, 0),
        )
        machine_id = sync_stamp.ensure_local_machine(conn)
        conn.commit()
    finally:
        conn.close()
    return machine_id


@pytest.fixture(scope="module")
def sync_rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SyncRig]:
    root = tmp_path_factory.mktemp("oj-cloud-sync")
    db = root / "data" / "state" / "state.db"
    with pytest.MonkeyPatch.context() as patch:
        for name in CLOUDSYNC_ENV:
            patch.delenv(name, raising=False)
        machine_id = _seed(db)
        sync_status.write_result(db.parent.parent, sync_status.SyncResult(SEEDED_AT, "ok", LAST_MESSAGE, 3, 1))
        app = create_app(
            backend=SqliteBackend(db),
            hostname="test-host",
            state_db_path=str(db),
            mount_frontend=False,
            client_error_log_dir=root / "client-errors",
            client_event_log_dir=root / "client-events",
        )
        served: list[tuple[str, str]] = []

        @app.middleware("http")
        async def _record(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
            served.append((request.method, request.url.path))
            return await call_next(request)

        config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
        server, thread = start_uvicorn_in_thread(config, what="the OJ cloud sync engine")
        port = server.servers[0].sockets[0].getsockname()[1]
        try:
            yield SyncRig(OjRig(base_url=f"http://127.0.0.1:{port}"), machine_id, served)
        finally:
            server.should_exit = True
            thread.join(timeout=15.0)


def test_a_pin_set_by_oj_is_listed_for_that_machine_with_its_mode(sync_rig: SyncRig) -> None:
    """[if] OJ pins a playlist to a machine [then] playlist_pin_list for that machine lists it with the mode, [else stop]."""
    rig, machine_id = sync_rig.rig, sync_rig.machine_id
    stored = rig.run_tool("playlist_pin_set", {"machine_id": machine_id, "playlist_id": PLAYLIST_ID, "mode": "pinned"})
    pin = {"machine_id": machine_id, "playlist_id": PLAYLIST_ID, "playlist_name": PLAYLIST_NAME, "mode": "pinned"}
    assert stored == pin
    assert rig.run_tool("playlist_pin_list", {"machine_id": machine_id}) == {"pins": [pin]}
    assert rig.run_tool("playlist_pin_list", {"machine_id": "another-machine"}) == {"pins": []}
    assert rig.tool("playlist_pin_set").gate == "confirm"
    assert rig.tool("playlist_pin_list").gate == "read"


@pytest.mark.parametrize("mode", ["keep", "PINNED", None, 1])
def test_a_mode_the_route_does_not_accept_fails_before_any_request(sync_rig: SyncRig, mode: object) -> None:
    """[if] mode is not one the route accepts [then] playlist_pin_set fails invalid_arguments before any request, [else stop]."""
    before = len(sync_rig.served)
    with pytest.raises(ToolFailure) as caught:
        sync_rig.rig.run_tool(
            "playlist_pin_set", {"machine_id": sync_rig.machine_id, "playlist_id": PLAYLIST_ID, "mode": mode}
        )
    assert caught.value.code == "invalid_arguments"
    assert len(sync_rig.served) == before


def test_the_mode_enum_is_the_routes_own_sync_mode_literal(sync_rig: SyncRig) -> None:
    """[if] the tool's mode enum drifts from the route's SyncMode literal [then] OJ offers a mode the engine refuses, [else stop]."""
    assert get_args(SyncMode) == cloud_sync.PIN_MODES
    assert sync_rig.rig.tool("playlist_pin_set").parameters["properties"]["mode"]["enum"] == list(get_args(SyncMode))


def test_an_unknown_playlist_fails_engine_error_naming_404(sync_rig: SyncRig) -> None:
    """[if] OJ pins a playlist id the library lacks [then] the tool fails engine_error naming 404, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        sync_rig.rig.run_tool(
            "playlist_pin_set", {"machine_id": sync_rig.machine_id, "playlist_id": "no-such-list", "mode": "cached"}
        )
    assert caught.value.code == "engine_error"
    assert "404" in str(caught.value)


def test_cloudsync_status_answers_the_trimmed_fields_without_the_journal(sync_rig: SyncRig) -> None:
    """[if] cloudsync_status passes the result journal through or drops a field [then] OJ misreads sync state, [else stop]."""
    status = sync_rig.rig.run_tool("cloudsync_status", {})
    assert tuple(status) == cloud_sync.STATUS_FIELDS
    assert status["configured"] is False
    assert status["enabled"] is False
    assert status["reason"] == "CloudSync is not configured."
    assert status["last_result"] == {"status": "ok", "message": LAST_MESSAGE}
    assert status["last_push_at"] == SEEDED_AT
    assert sync_rig.rig.tool("cloudsync_status").gate == "read"


def test_no_tool_in_the_module_calls_the_sync_run(sync_rig: SyncRig) -> None:
    """[if] the module is collected [then] running every one of its tools never reaches /cloudsync/sync, [else stop]."""
    args = {
        "cloudsync_status": {},
        "playlist_pin_list": {},
        "playlist_pin_set": {"machine_id": sync_rig.machine_id, "playlist_id": PLAYLIST_ID, "mode": "stream"},
    }
    assert [tool.name for tool in cloud_sync.TOOLS] == list(args)
    before = len(sync_rig.served)
    for tool in cloud_sync.TOOLS:
        sync_rig.rig.run_tool(tool.name, args[tool.name])
    paths = {path for _, path in sync_rig.served[before:]}
    assert paths == set(cloud_sync.ROUTES)
    assert not any(path.startswith("/api/v1/cloudsync/sync") for _, path in sync_rig.served)
