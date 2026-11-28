"""GET /rb-meta reads availability from the request's library state db (issue #15829).

The availability helpers take a ``state_db_path`` and fall back to the
import-time global ``apps.adapters.rekordbox.config.STATE_DB`` only when none
is passed. The rb-meta handler used to pass none, so a request served by one
app could read ``track_locations`` from another app's ``state.db``. It now
passes ``get_library_state_db`` (``app.state.state_db_path``), the way the
library and autolist routes already do.

Each case puts the track's only present copy in a ``track_locations`` row of
the app's library db, with the primary path gone from disk, so ``file_exists``
is true only when that db is the one read.

[if] rb-meta reads file_exists from any db but the request's library state db [then] fail, [else stop].

Regression one-liners:
  - if a rekordbox-mapped track's file_exists reads the global db instead of app.state.state_db_path then broken
  - if a local track's file_exists reads the global db instead of app.state.state_db_path then broken
  - if a missing global STATE_DB stops rb-meta answering from the request's db then broken
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.adapters.rekordbox.models import RbContent
from apps.shared.state import db as state_db
from apps.shared.state import locations
from apps.webui.server import rb_vendor
from apps.webui.server.routes.rb_assets import router
from apps.webui.server.sqlite_backend import make_backend

pytestmark = [pytest.mark.requirement("LIBHY-16934")]

MAPPED_SID = "a" * 40
LOCAL_SID = "b" * 40
DURATION_MS = 240_000


def _insert_track(path: Path, stable_id: str, file_path: str) -> None:
    conn = state_db.open_rw(path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, "
            "file_path, created_at, updated_at) "
            "VALUES (?, 'inferred', ?, ?, '2026-01-01', '2026-01-01')",
            (stable_id, DURATION_MS, file_path),
        )
        conn.commit()
    finally:
        conn.close()


def _add_location(path: Path, stable_id: str, file_path: Path) -> None:
    conn = state_db.open_rw(path)
    try:
        locations.upsert_location(
            conn,
            stable_id=stable_id,
            kind="local",
            file_path=str(file_path),
            role="alternate",
            now="2026-11-25T00:00:00Z",
        )
        conn.commit()
    finally:
        conn.close()


def _app(library_db: Path, tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.state.state_db_path = str(library_db)
    app.state.backend = make_backend(tmp_path / "backend-never-attached.db")
    app.include_router(router, prefix="/api/v1")
    return app


def _meta(client: TestClient, stable_id: str) -> dict:
    response = client.get(f"/api/v1/tracks/{stable_id}/rb-meta")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def copies(tmp_path: Path) -> tuple[Path, Path]:
    """(primary path that is gone, alternate copy that is on disk)."""
    alternate = tmp_path / "copies" / "alternate.mp3"
    alternate.parent.mkdir()
    alternate.write_bytes(b"\x00" * 1_000_000)
    return tmp_path / "moved away" / "primary.mp3", alternate


@pytest.fixture
def mapped_content(copies: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> RbContent:
    """A rekordbox-mapped track whose FolderPath no longer exists."""
    primary, _ = copies
    content = RbContent(
        stable_id=MAPPED_SID,
        vendor_id="9001",
        folder_path=str(primary),
        image_path=None,
        analysis_data_path=None,
        length_s=DURATION_MS // 1000,
        comment=None,
        genre=None,
    )
    monkeypatch.setattr(rb_vendor, "resolve_content", lambda sid: content)
    monkeypatch.setattr(rb_vendor, "cached_beatgrid_issue", lambda c: None)
    monkeypatch.setattr(rb_vendor, "count_cues", lambda vid: 0)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", primary.parent / "absent.db")
    return content


@pytest.fixture
def library_db(tmp_path: Path, copies: tuple[Path, Path]) -> Path:
    """The app's own library db: the only one holding the alternate copy."""
    primary, alternate = copies
    path = tmp_path / "library" / "state.db"
    path.parent.mkdir()
    for sid in (MAPPED_SID, LOCAL_SID):
        _insert_track(path, sid, str(primary))
        _add_location(path, sid, alternate)
    return path


@pytest.fixture
def other_db(tmp_path: Path, copies: tuple[Path, Path]) -> Path:
    """Another backend's db: knows the tracks, but has no location rows."""
    primary, _ = copies
    path = tmp_path / "other" / "state.db"
    path.parent.mkdir()
    for sid in (MAPPED_SID, LOCAL_SID):
        _insert_track(path, sid, str(primary))
    return path


@pytest.fixture
def client(library_db: Path, other_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(rb_config, "STATE_DB", other_db)
    with TestClient(_app(library_db, tmp_path)) as test_client:
        yield test_client


@pytest.mark.usefixtures("mapped_content")
def test_mapped_track_reads_file_exists_from_the_library_db(client: TestClient) -> None:
    """[if] only the app's library db has the location row [then] rb-meta reports file_exists from it, [else stop]."""
    meta = _meta(client, MAPPED_SID)
    assert meta["vendor"] == "rekordbox"
    assert meta["file_exists"] is True


def test_local_track_reads_file_exists_from_the_library_db(client: TestClient) -> None:
    """[if] a local track's only present copy is in the library db [then] its file_exists is true, [else stop]."""
    meta = _meta(client, LOCAL_SID)
    assert meta["vendor"] == "local"
    assert meta["file_exists"] is True


@pytest.mark.usefixtures("mapped_content")
def test_missing_global_state_db_still_answers_from_the_request_db(
    library_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] config.STATE_DB names a file that does not exist [then] rb-meta answers from the request's db, [else stop]."""
    missing = tmp_path / "nowhere" / "state.db"
    monkeypatch.setattr(rb_config, "STATE_DB", missing)
    with TestClient(_app(library_db, tmp_path)) as client:
        meta = _meta(client, MAPPED_SID)
    assert meta["file_exists"] is True
    assert not missing.exists()
