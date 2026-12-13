"""PREFLIGHT-02 (issue #2589, #2653): the dismissed-empty library must not lock a
brand-new user out of the app forever behind a preflight gate that never
knew "Continue without importing" was a real, intentional answer.

Dismissed state is produced only by ``POST /api/v1/setup/dismiss`` (issue
#2653). The engine app's own boot creates the empty ``state.db`` for the
dismissed-with-tracks case; the legacy webui daemon (no ``state.db``) covers
the exact issue #2589 repro.

[if] a dismissed-empty library reports fail [then] the boot gate never clears, [else stop].
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.engine_core.app import create_app as create_engine_app
from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.setup import record as setup_record
from apps.engine_core.setup.api import router as setup_router
from apps.shared.state import db as state_db
from apps.webui.server import preflight_checks
from apps.webui.server.app import create_app as create_webui_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.preflight_checks import LIBRARY_ATTACHED_DISMISSED_REMEDIATION
from tests.engine_core.conftest import build_identity

pytestmark = pytest.mark.requirement("PREFLIGHT-02")


def _insert_track(state_path: Path, stable_id: str) -> None:
    conn = state_db.open_rw(state_path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, "
            "file_path, created_at, updated_at) "
            "VALUES (?, 'inferred', 210000, '/music/present.mp3', '2026-01-01', '2026-01-01')",
            (stable_id,),
        )
        conn.commit()
    finally:
        conn.close()


def _patch_rb_paths(monkeypatch: pytest.MonkeyPatch, data_dir: Path, state_path: Path) -> None:
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", data_dir / "absent-master.db")


def _build_engine_client(monkeypatch: pytest.MonkeyPatch, data_dir: Path) -> tuple[TestClient, EngineConfig]:
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    cfg = EngineConfig(data_dir=data_dir)
    _patch_rb_paths(monkeypatch, data_dir, cfg.state_db)
    app = create_engine_app(cfg)
    return TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False), cfg


@contextmanager
def _build_legacy_webui_client(
    monkeypatch: pytest.MonkeyPatch, data_dir: Path, *, create_state_db: bool
) -> Iterator[TestClient]:
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    """Legacy daemon with setup router mounted (issue #2653 no-state.db path)."""
    state_path = data_dir / "state" / "state.db"
    if create_state_db:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_db.open_rw(state_path).close()
    _patch_rb_paths(monkeypatch, data_dir, state_path)
    app = create_webui_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        syncthing_status_fn=lambda: None,
        state_db_path=str(state_path),
        mount_frontend=False,
    )
    app.include_router(setup_router, prefix="/api/v1")
    jobs_db = data_dir / "state" / "jobs.db"
    jobs_db.parent.mkdir(parents=True, exist_ok=True)
    store = JobStore(jobs_db, boot_id="boot-preflight-dismiss", owner_pid=os.getpid())
    store.recover()
    app.state.engine_cfg = EngineConfig(data_dir=data_dir)
    app.state.jobs_store = store
    app.state.build_identity = build_identity("payload")
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client
    finally:
        store.close()


def _dismiss(client: TestClient, data_dir: Path, dismissed: bool) -> None:
    response = client.post("/api/v1/setup/dismiss", json={"dismissed": dismissed})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dismissed"] is dismissed
    assert setup_record.read(data_dir).dismissed is dismissed


def _check(body: dict, check_id: str) -> dict:
    matches = [c for c in body["checks"] if c["id"] == check_id]
    assert len(matches) == 1, f"expected exactly one {check_id!r} row, got {matches}"
    return matches[0]


# ----- engine app: dismissed state through the real route -------------------


def test_fresh_engine_not_dismissed_stays_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A fresh engine boot with an empty state.db and no dismissal stays fail."""
    client, _cfg = _build_engine_client(monkeypatch, tmp_path)
    body = client.get("/api/v1/preflight").json()
    row = _check(body, "library-attached")
    assert row["status"] == "fail"
    assert "0 tracks" in row["detail"]


def test_dismissed_empty_via_route_is_pending_not_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Dismiss through POST /api/v1/setup/dismiss; preflight must clear the gate."""
    client, _cfg = _build_engine_client(monkeypatch, tmp_path)
    _dismiss(client, tmp_path, True)
    body = client.get("/api/v1/preflight").json()
    assert body["status"] == "pass"
    row = _check(body, "library-attached")
    assert row["status"] == "pending"
    assert "0 tracks" in row["detail"]
    assert "dismissed" in row["detail"]
    assert row["remediation"] == LIBRARY_ATTACHED_DISMISSED_REMEDIATION
    assert "Run setup" in row["remediation"]


def test_rerunning_setup_via_route_restores_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Re-arm matches runSetup: dismiss true then dismiss false."""
    client, _cfg = _build_engine_client(monkeypatch, tmp_path)
    _dismiss(client, tmp_path, True)
    _dismiss(client, tmp_path, False)
    body = client.get("/api/v1/preflight").json()
    row = _check(body, "library-attached")
    assert row["status"] == "fail"


def test_attached_library_passes_regardless_of_dismissed_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real library always passes; dismissed flag only matters while empty."""
    # The track's file is absent, so audio-access spawns a probe child and reads "pending"
    # (pass). That proves verdict logic, not latency: on a loaded nightly runner
    # (windows-box-wsl-5, run 47733228254, Mon 7 Dec 2026, this call took 146 s) the spawn alone
    # outran the 3 s product timeout and read "fail". test_preflight.py pins the timeout.
    monkeypatch.setattr(preflight_checks, "AUDIO_ACCESS_TIMEOUT_S", 60.0)
    for dismissed in (True, False):
        data_dir = tmp_path / f"dismissed-{dismissed}"
        client, cfg = _build_engine_client(monkeypatch, data_dir)
        _insert_track(cfg.state_db, "a" * 40)
        _dismiss(client, data_dir, dismissed)
        body = client.get("/api/v1/preflight").json()
        assert body["status"] == "pass", dismissed
        row = _check(body, "library-attached")
        assert row["status"] == "pass", dismissed
        assert row["detail"] == "1 tracks"


def test_dismissed_empty_no_state_db_is_pending_not_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue #2589 repro: legacy daemon, no state.db, dismissed via the real route."""
    with _build_legacy_webui_client(monkeypatch, tmp_path, create_state_db=False) as client:
        _dismiss(client, tmp_path, True)
        body = client.get("/api/v1/preflight").json()
    assert body["status"] == "pass"
    row = _check(body, "library-attached")
    assert row["status"] == "pending"
    assert "dismissed" in row["detail"]
    assert row["remediation"] == LIBRARY_ATTACHED_DISMISSED_REMEDIATION


def test_malformed_setup_record_fails_loudly_not_silently(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Corrupt setup.json cannot be produced by the route; corruption is the input under test."""
    (tmp_path / "setup.json").write_text("{not valid json", encoding="utf-8")
    with _build_legacy_webui_client(monkeypatch, tmp_path, create_state_db=False) as client:
        body = client.get("/api/v1/preflight").json()
    assert body["status"] == "fail"
    row = _check(body, "library-attached")
    assert row["status"] == "fail"
    assert "setup record" in row["detail"]
    assert "could not be read" in row["detail"]


# ----- resolver unification: health and preflight agree ---------------------


def test_health_and_preflight_resolve_the_identical_state_db_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] health and preflight disagree on state.db existence [then] broken (#2589)."""
    state_path = tmp_path / "state" / "state.db"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    _insert_track(state_path, "b" * 40)
    with _build_legacy_webui_client(monkeypatch, tmp_path, create_state_db=False) as client:
        health_body = client.get("/api/v1/health").json()
        preflight_body = client.get("/api/v1/preflight").json()

    assert Path(health_body["state_db"]["path"]) == state_path

    state_db_row = _check(preflight_body, "state-db")
    library_row = _check(preflight_body, "library-attached")
    assert "no state.db" not in state_db_row["detail"]
    assert "no state.db" not in library_row["detail"]
    assert library_row["status"] == "pass"
