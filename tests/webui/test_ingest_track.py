"""[if] one audio path is added [then] HTTP writes only that file, [else stop]."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter
from apps.webui.server import ingest_enrichment
from apps.webui.server.app import create_app
from apps.webui.server.routes import ingest_track
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.shared.state.test_ingest_folder_single_file import write_audio

pytestmark = pytest.mark.requirement("LIBM-16634")
URL = "/api/v1/ingest/track"


@pytest.fixture(name="ingest_app")
def ingest_app_fixture(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    db_path = data_dir / "state" / "state.db"
    state_db.open_rw(db_path).close()
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    app = create_app(
        backend=SqliteBackend(db_path),
        state_db_path=str(db_path),
        mount_frontend=False,
        enable_cors=False,
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    # Observe the enrichment dependency, checking it can already read the committed row.
    registered = []

    class Coordinator:
        def register(self, batch, ids, source, *, duplicates=0):
            with sqlite3.connect(db_path) as conn:
                for sid in ids:
                    assert conn.execute("SELECT 1 FROM tracks WHERE stable_id = ?", (sid,)).fetchone()
            registered.append((batch, list(ids), source, duplicates))

    monkeypatch.setattr(ingest_enrichment, "coordinator_for", lambda _app: Coordinator())
    app.state.test_registered = registered
    return app


@pytest.fixture
def client(ingest_app):
    return TestClient(ingest_app)


def counts(app):
    with sqlite3.connect(app.state.state_db_path) as conn:
        return tuple(
            conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("tracks", "events", "adapters", "local_changelog")
        )


def test_add_is_durable_idempotent_and_never_scans_parent(client, ingest_app, tmp_path):
    selected = write_audio(tmp_path / "music" / "picked file.WAV")
    write_audio(selected.parent / "sibling.wav")
    write_audio(selected.parent / "nested" / "peer.wav")
    original = selected.read_bytes()
    result = client.post(URL, json={"path": str(selected)})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body == {"stable_id": body["stable_id"], "file_path": str(selected), "inserted": True}
    read = client.get(f"/api/v1/tracks/{body['stable_id']}")
    assert read.status_code == 200, read.text
    assert read.json()["file_path"] == str(selected)
    with sqlite3.connect(ingest_app.state.state_db_path) as conn:
        assert conn.execute("SELECT stable_id, file_path FROM tracks").fetchall() == [
            (body["stable_id"], str(selected))
        ]
    again = client.post(URL, json={"path": str(selected)})
    assert again.json() == {**body, "inserted": False}
    assert selected.read_bytes() == original
    assert not (tmp_path / "data" / "_ingest").exists()
    assert not (tmp_path / "_ingest").exists()
    assert len(ingest_app.state.test_registered) == 2
    assert len({call[0] for call in ingest_app.state.test_registered}) == 2
    assert all(call[2] == "direct-file" for call in ingest_app.state.test_registered)


@pytest.mark.parametrize(
    "kind,status",
    [
        ("missing", 404),
        ("text", 422),
        ("corrupt", 422),
        ("empty", 422),
        ("directory", 422),
        ("relative", 422),
        ("body", 422),
        ("extra", 422),
        ("blank", 422),
    ],
)
def test_invalid_path_changes_nothing(client, ingest_app, tmp_path, kind, status):
    path = tmp_path / "bad.wav"
    payload = {"path": str(path)}
    if kind == "text":
        path = tmp_path / "notes.txt"
        path.write_text("notes", encoding="utf-8")
        payload = {"path": str(path)}
    elif kind in {"corrupt", "empty"}:
        path.write_bytes(b"not audio" if kind == "corrupt" else b"")
    elif kind == "directory":
        path.mkdir()
    elif kind == "relative":
        payload = {"path": "song.wav"}
    elif kind == "body":
        payload = {}
    elif kind == "extra":
        payload["unknown"] = True
    elif kind == "blank":
        payload = {"path": ""}
    before = counts(ingest_app)
    response = client.post(URL, json=payload)
    assert response.status_code == status, response.text
    assert counts(ingest_app) == before
    assert ingest_app.state.test_registered == []


def test_corrupt_replacement_is_not_success(client, ingest_app, tmp_path):
    path = write_audio(tmp_path / "picked.wav")
    assert client.post(URL, json={"path": str(path)}).status_code == 200
    before = counts(ingest_app)
    path.write_bytes(b"broken replacement")
    assert client.post(URL, json={"path": str(path)}).status_code == 422
    assert counts(ingest_app) == before
    assert len(ingest_app.state.test_registered) == 1


def test_explicit_add_restores_removed_track(client, ingest_app, tmp_path):
    path = write_audio(tmp_path / "picked.wav")
    sid = client.post(URL, json={"path": str(path)}).json()["stable_id"]
    conn = state_db.open_rw(Path(ingest_app.state.state_db_path))
    try:
        with StateWriter(conn, actor="test") as writer:
            writer.remove_from_library(sid)
    finally:
        conn.close()
    result = client.post(URL, json={"path": str(path)})
    assert result.status_code == 200, result.text
    assert result.json() == {"stable_id": sid, "file_path": str(path), "inserted": False}
    with sqlite3.connect(ingest_app.state.state_db_path) as conn:
        deleted, restored = conn.execute(
            "SELECT deleted_at, restored_at FROM tracks WHERE stable_id = ?", (sid,)
        ).fetchone()
        assert deleted is None and restored


def test_missing_db_is_not_created(client, ingest_app, tmp_path):
    path = write_audio(tmp_path / "picked.wav")
    missing = tmp_path / "absent.db"
    ingest_app.state.state_db_path = missing
    assert client.post(URL, json={"path": str(path)}).status_code == 503
    assert not missing.exists()
    assert ingest_app.state.test_registered == []


@pytest.mark.parametrize("boundary", ["cantopen", "readonly", "permission"])
def test_existing_db_unavailable_returns_503(client, ingest_app, tmp_path, monkeypatch, boundary):
    """Exercise real SQLite refusals; permission injection covers the OS boundary."""
    path = write_audio(tmp_path / "picked.wav")
    before = counts(ingest_app)
    opened = []

    def unavailable(db_path):
        if boundary == "permission":
            raise PermissionError("state storage denied")
        # Opening a directory produces real SQLITE_CANTOPEN. A read-only handle
        # exercises SQLITE_READONLY at the writer transaction, after open succeeds.
        target = db_path.parent if boundary == "cantopen" else db_path
        conn = sqlite3.connect(
            f"{target.as_uri()}?mode=ro",
            uri=True,
            isolation_level=None,
            check_same_thread=False,
        )
        opened.append(conn)
        return conn

    monkeypatch.setattr(state_db, "open_rw", unavailable)
    response = client.post(URL, json={"path": str(path)})
    assert response.status_code == 503, response.text
    assert "state DB unavailable" in response.json()["detail"]
    assert counts(ingest_app) == before
    assert ingest_app.state.test_registered == []
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")


def test_unexpected_db_error_propagates(client, ingest_app, tmp_path, monkeypatch):
    path = write_audio(tmp_path / "picked.wav")
    before = counts(ingest_app)
    # A genuine SQL programming error must not be translated to storage unavailability.
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    monkeypatch.setattr(state_db, "open_rw", lambda _path: conn)
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        client.post(URL, json={"path": str(path)})
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")
    assert counts(ingest_app) == before
    assert ingest_app.state.test_registered == []


def test_shared_file_identities_choose_strongest_tier(client, ingest_app, tmp_path):
    path = write_audio(tmp_path / "picked.wav")
    conn = state_db.open_rw(Path(ingest_app.state.state_db_path))
    try:
        with StateWriter(conn, actor="test") as writer:
            for sid, tier in [("a-inferred", "inferred"), ("b-fingerprint", "fingerprint"), ("z-isrc", "isrc")]:
                writer.upsert_track(
                    stable_id=sid,
                    stable_id_tier=tier,
                    title="picked",
                    artists=[],
                    album=None,
                    isrc="GBAAA0000001" if tier == "isrc" else None,
                    duration_ms=100,
                    file_path=str(path),
                )
    finally:
        conn.close()
    response = client.post(URL, json={"path": str(path)})
    assert response.status_code == 200, response.text
    assert response.json() == {"stable_id": "z-isrc", "file_path": str(path), "inserted": False}
    with sqlite3.connect(ingest_app.state.state_db_path) as conn:
        assert conn.execute("SELECT count(*) FROM tracks WHERE deleted_at IS NULL").fetchone()[0] == 3
    assert ingest_app.state.test_registered[0][1] == ["z-isrc"]


@pytest.mark.parametrize("boundary,status", [("dataless", 422), ("permission", 403)])
def test_filesystem_boundary_refusals(client, ingest_app, tmp_path, monkeypatch, boundary, status):
    path = write_audio(tmp_path / "picked.wav")
    if boundary == "dataless":
        monkeypatch.setattr(ingest_track.fs_residency, "is_dataless_stub", lambda _info: True)
    else:
        # Permission outcome injection covers the OS boundary, not a real permission dialog.
        def denied(_path):
            raise PermissionError("denied")

        monkeypatch.setattr(ingest_track.audio_playable, "probe_playable_audio", denied)
    before = counts(ingest_app)
    assert client.post(URL, json={"path": str(path)}).status_code == status
    assert counts(ingest_app) == before
    assert ingest_app.state.test_registered == []


def test_stem_output_is_refused(client, ingest_app, tmp_path):
    path = write_audio(tmp_path / "stems" / "vocals.wav")
    before = counts(ingest_app)
    assert client.post(URL, json={"path": str(path)}).status_code == 422
    assert counts(ingest_app) == before
    assert ingest_app.state.test_registered == []


@pytest.mark.parametrize("change", ["disappear", "corrupt"])
def test_change_during_ingest_rolls_back(client, ingest_app, tmp_path, monkeypatch, change):
    path = write_audio(tmp_path / "picked.wav")
    real_collect = ingest_track.folder.collect_audio

    def changed(roots):
        entries = real_collect(roots)
        if change == "disappear":
            path.unlink()
        else:
            path.write_bytes(b"corrupt replacement")
        return entries

    monkeypatch.setattr(ingest_track.folder, "collect_audio", changed)
    before = counts(ingest_app)
    assert client.post(URL, json={"path": str(path)}).status_code == 422
    assert counts(ingest_app) == before
    assert ingest_app.state.test_registered == []
