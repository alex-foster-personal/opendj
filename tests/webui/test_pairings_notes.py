"""PATCH a pairing's transition note with If-Match (PAIR-16825).

[if] a pairing is patched with a note and its current etag [then] the response and a later GET show the note and a newer updated_at, [else stop]
[if] the If-Match header is missing or stale [then] the route answers 428 or 412 and the note is unchanged, [else stop]
[if] the pairing id does not exist or notes is over 1000 characters [then] the route answers 404 or 422, [else stop]
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from apps.shared.pairings import PairingsRepo
from apps.shared.state import db as state_db
from apps.webui.server.backend import ConflictError, NotFoundError, Pairing
from apps.webui.server.etag import compute_etag
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.webui.app_fixtures import client_fixture  # noqa: F401  (pytest fixtures)

pytestmark = pytest.mark.requirement("PAIR-16825")


def _seeded(seed_backend) -> tuple[Pairing, str]:
    pairing = seed_backend.list_pairings()[0]
    return pairing, compute_etag(pairing.pairing_id, pairing.updated_at)


def _patch(client, pairing_id: str, body: dict[str, Any], etag: str | None):
    headers = {} if etag is None else {"If-Match": etag}
    return client.patch(f"/api/v1/pairings/{pairing_id}", json=body, headers=headers)


# ----- HTTP route ---------------------------------------------------------


def test_patch_notes_with_current_etag_updates_note_and_updated_at(client, seed_backend):
    """If a pairing is patched with its current etag then the response and a later GET show the note, else stop."""
    pairing, etag = _seeded(seed_backend)
    r = _patch(client, pairing.pairing_id, {"notes": "16 bars, bass swap"}, etag)
    assert r.status_code == 200
    body = r.json()
    assert body["notes"] == "16 bars, bass swap"
    assert body["updated_at"] > pairing.updated_at
    [listed] = [p for p in client.get("/api/v1/pairings").json() if p["pairing_id"] == pairing.pairing_id]
    assert listed["notes"] == "16 bars, bass swap"
    assert listed["updated_at"] == body["updated_at"]


def test_patch_notes_without_if_match_is_428_and_note_unchanged(client, seed_backend):
    """If If-Match is missing then the route answers 428 and the note is unchanged, else stop."""
    pairing, _ = _seeded(seed_backend)
    r = _patch(client, pairing.pairing_id, {"notes": "new"}, None)
    assert r.status_code == 428
    assert seed_backend.list_pairings()[0].notes == pairing.notes


def test_patch_notes_with_stale_etag_is_412_and_note_unchanged(client, seed_backend):
    """If If-Match is stale then the route answers 412 with the current etag and the note is unchanged, else stop."""
    pairing, etag = _seeded(seed_backend)
    r = _patch(client, pairing.pairing_id, {"notes": "new"}, '"stale"')
    assert r.status_code == 412
    assert r.headers["ETag"] == etag
    assert r.json()["etag"] == etag
    assert seed_backend.list_pairings()[0].notes == pairing.notes


def test_patch_notes_unknown_pairing_is_404(client):
    """If the pairing id does not exist then the route answers 404, else stop."""
    r = _patch(client, "no-such-pairing", {"notes": "x"}, compute_etag("no-such-pairing", "2026-01-01T00:00:00Z"))
    assert r.status_code == 404


def test_patch_notes_over_1000_chars_is_422(client, seed_backend):
    """If notes is over 1000 characters then the route answers 422 and the note is unchanged, else stop."""
    pairing, etag = _seeded(seed_backend)
    r = _patch(client, pairing.pairing_id, {"notes": "x" * 1001}, etag)
    assert r.status_code == 422
    assert seed_backend.list_pairings()[0].notes == pairing.notes


def test_patch_notes_exactly_1000_chars_ok(client, seed_backend):
    """If notes is exactly 1000 characters then the patch succeeds, else stop."""
    pairing, etag = _seeded(seed_backend)
    r = _patch(client, pairing.pairing_id, {"notes": "x" * 1000}, etag)
    assert r.status_code == 200
    assert r.json()["notes"] == "x" * 1000


def test_patch_notes_body_must_name_notes(client, seed_backend):
    """If the body omits notes or names another field then the route answers 422, else stop."""
    pairing, etag = _seeded(seed_backend)
    assert _patch(client, pairing.pairing_id, {}, etag).status_code == 422
    assert _patch(client, pairing.pairing_id, {"notes": "x", "source": "ai"}, etag).status_code == 422


@pytest.mark.parametrize("cleared", [None, "", "   "])
def test_patch_notes_null_or_blank_clears_note(client, seed_backend, cleared):
    """If notes is null or blank then the stored note becomes none, else stop."""
    pairing, etag = _seeded(seed_backend)
    r = _patch(client, pairing.pairing_id, {"notes": cleared}, etag)
    assert r.status_code == 200
    assert r.json()["notes"] is None


def test_patch_notes_publishes_library_changed(client, seed_backend, monkeypatch):
    """If a note is patched then library.changed is published for that pairing, else stop."""
    calls: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        "apps.webui.server.routes.pairings.publish",
        lambda kind, payload: calls.append((kind, payload)),
    )
    pairing, etag = _seeded(seed_backend)
    assert _patch(client, pairing.pairing_id, {"notes": "n"}, etag).status_code == 200
    assert calls == [("library.changed", {"kind": "pairings", "ids": [pairing.pairing_id]})]


# ----- SqliteBackend ------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    state_db.open_rw(path).close()
    return path


def _http_pairing() -> Pairing:
    now = _now()
    return Pairing(
        pairing_id="client-side-id",
        from_stable_id="a",
        to_stable_id="b",
        direction="->",
        source="manual",
        notes="old",
        snapshot=None,
        created_at=now,
        updated_at=now,
    )


def test_sqlite_patch_notes_survives_restart_and_mirrors_owned_edge(db_path: Path) -> None:
    """If an HTTP pairing's note is patched then a new backend and the owned graph edge read it, else stop."""
    created = SqliteBackend(db_path).create_pairing(_http_pairing())
    updated = SqliteBackend(db_path).update_pairing_notes(
        created.pairing_id,
        "16 bars, bass swap",
        expected_etag=compute_etag(created.pairing_id, created.updated_at),
    )
    assert updated.notes == "16 bars, bass swap"
    assert updated.updated_at > created.updated_at
    [listed] = SqliteBackend(db_path).list_pairings()
    assert listed == updated
    conn = sqlite3.connect(db_path)
    try:
        [edge] = list(PairingsRepo(conn, ensure_schema=False).list_all())
    finally:
        conn.close()
    assert edge.notes == "16 bars, bass swap"


def test_sqlite_patch_notes_checks_etag_and_existence(db_path: Path) -> None:
    """If the etag is stale or the id unknown then the backend raises and the note is unchanged, else stop."""
    backend = SqliteBackend(db_path)
    created = backend.create_pairing(_http_pairing())
    with pytest.raises(ConflictError):
        backend.update_pairing_notes(created.pairing_id, "new", expected_etag='"stale"')
    with pytest.raises(NotFoundError):
        backend.update_pairing_notes("no-such-pairing", "new", expected_etag='"x"')
    assert backend.list_pairings()[0].notes == "old"


def test_sqlite_patch_notes_on_cli_edge_keeps_confidence(db_path: Path) -> None:
    """If a CLI-only graph edge is patched by its listed id then it gets the note and keeps its confidence, else stop."""
    conn = state_db.open_rw(db_path)
    try:
        PairingsRepo(conn).add("a", "b", direction="into", source="learned", notes="cli", confidence=0.7)
    finally:
        conn.close()
    backend = SqliteBackend(db_path)
    [listed] = backend.list_pairings()
    updated = backend.update_pairing_notes(
        listed.pairing_id,
        "patched",
        expected_etag=compute_etag(listed.pairing_id, listed.updated_at),
    )
    assert updated.pairing_id == listed.pairing_id
    assert updated.notes == "patched"
    assert updated.source == "learned"
    assert updated.updated_at >= listed.updated_at
    conn = sqlite3.connect(db_path)
    try:
        [edge] = list(PairingsRepo(conn, ensure_schema=False).list_all())
    finally:
        conn.close()
    assert edge.notes == "patched"
    assert edge.confidence == 0.7
    assert SqliteBackend(db_path).list_pairings() == [updated]
