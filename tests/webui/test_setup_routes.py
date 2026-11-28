"""SETUP-22 route coverage: folder detect and import over hostile real paths.

[if] setup folder routes face missing, mixed, or unicode paths [then] tests pin honest refusals or partial imports, [else stop].
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.setup import detect, importer
from apps.engine_core.setup.api import router as setup_router
from apps.shared.state import db as state_db
from tests.engine_core.conftest import build_identity
from tests.webui.fixtures.setup_paths import (
    missing_folder,
    mixed_zero_byte_and_valid,
    unicode_repeated_spaces_folder,
)

pytestmark = pytest.mark.requirement("SETUP-14275")

API = "/api/v1/setup"


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    (target / "state").mkdir(parents=True)
    state_db.open_rw(target / "state" / detect.STATE_DB_NAME).close()
    return target


@pytest.fixture
def setup_client(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(setup_router, prefix="/api/v1")
    jobs_db = tmp_path / "jobs.db"
    store = JobStore(jobs_db, boot_id="boot-setup-routes", owner_pid=os.getpid())
    store.recover()
    app.state.engine_cfg = EngineConfig(data_dir=data_dir)
    app.state.jobs_store = store
    app.state.build_identity = build_identity("payload")
    try:
        with TestClient(app) as client:
            yield client
    finally:
        store.close()


def _emit_sink() -> tuple[list[tuple[float, str]], Callable[[float, str], None]]:
    sink: list[tuple[float, str]] = []

    def emit(progress: float, message: str) -> None:
        sink.append((progress, message))

    return sink, emit


def test_missing_folder_detect_and_import_refuse_honestly(setup_client: TestClient, tmp_path: Path) -> None:
    """[if] a selected folder is missing [then] scan and import refuse it, [else stop]."""
    case = missing_folder(tmp_path / "sandbox")
    scan = setup_client.get(f"{API}/detect/folder", params={"path": str(case.path)}).json()
    assert scan["path"] == str(case.path)
    assert scan["exists"] is False
    assert scan["readable"] is False
    assert scan["denied"] is False
    assert scan["audio_files"] == 0
    assert scan["sample"] == []

    refused = setup_client.post(f"{API}/import/folder", json={"folders": [str(case.path)]})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["code"] == detect.CODE_REKORDBOX_NOT_FOUND


def test_mixed_zero_byte_and_valid_audio_partial_import_via_routes(
    setup_client: TestClient, data_dir: Path, tmp_path: Path
) -> None:
    """[if] a folder has zero-byte and valid audio [then] import keeps only playable, [else stop]."""
    case = mixed_zero_byte_and_valid(tmp_path / "sandbox")
    scan = setup_client.get(f"{API}/detect/folder", params={"path": str(case.root)}).json()
    assert scan["readable"] is True
    assert scan["denied"] is False
    assert scan["audio_files"] == case.valid_count + case.junk_count

    queued = setup_client.post(f"{API}/import/folder", json={"folders": [str(case.root)]})
    assert queued.status_code == 202, queued.text
    assert queued.json()["payload"]["roots"] == [str(case.root)]

    _sink, emit = _emit_sink()
    outcome = importer.run_folder_import(data_dir, emit=emit, roots=[case.root])
    assert outcome.tracks_written == case.valid_count
    assert outcome.files_rejected_unplayable >= case.junk_count

    last = setup_client.get(f"{API}/status").json()["last_import"]
    assert last["kind"] == "folder"
    assert last["tracks_written"] == case.valid_count
    assert last["files_rejected_unplayable"] >= case.junk_count


def test_unicode_and_repeated_spaces_folder_scans_and_imports(
    setup_client: TestClient, data_dir: Path, tmp_path: Path
) -> None:
    """[if] a folder has unicode and repeated-space names [then] scan and import all tracks, [else stop]."""
    case = unicode_repeated_spaces_folder(tmp_path / "sandbox")
    scan = setup_client.get(f"{API}/detect/folder", params={"path": str(case.root)}).json()
    assert scan["path"] == str(case.root)
    assert scan["readable"] is True
    assert scan["denied"] is False
    assert scan["audio_files"] == case.track_count
    assert len(scan["sample"]) == case.track_count

    queued = setup_client.post(f"{API}/import/folder", json={"folders": [str(case.root)]})
    assert queued.status_code == 202, queued.text

    _sink, emit = _emit_sink()
    outcome = importer.run_folder_import(data_dir, emit=emit, roots=[case.root])
    assert outcome.tracks_written == case.track_count
    assert outcome.files_seen == case.track_count

    last = setup_client.get(f"{API}/status").json()["last_import"]
    assert last["tracks_written"] == case.track_count
    assert last["files_rejected_unplayable"] == 0
