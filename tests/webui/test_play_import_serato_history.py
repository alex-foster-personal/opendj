"""Agent parity for the Serato history import: the HTTP twin of the module CLI (R-INTEROP-1).

The route runs against a temp ``_Serato_`` folder built with the Serato
history suite's own session writer, over a real state.db with two library
tracks. The event bus is the one double: it records what the route publishes.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters import library_import
from apps.shared.state import db as state_db
from apps.webui.server.routes import play_import
from apps.webui.server.sqlite_backend import make_backend
from tests.adapters.serato.test_history import START_A, START_B, START_C, _db, _oent, _serato, _session

URL = "/api/v1/plays/import/serato-history"


def _played_events(db: Path) -> int:
    conn = sqlite3.connect(db)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'track_played'").fetchone()[0])
    finally:
        conn.close()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    a, b = str(tmp_path / "Music" / "a.mp3"), str(tmp_path / "Music" / "b.mp3")
    serato = _serato(
        tmp_path,
        {
            "12.session": _session(
                _oent(a, START_A, played=True),
                _oent(b, START_B, played=False),
                _oent(b, START_C, played=True),
            )
        },
    )
    db = _db(tmp_path, {"a" * 40: a, "b" * 40: b})
    published: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(play_import, "publish", lambda topic, payload: published.append((topic, payload)))
    app = FastAPI()
    app.state.backend = make_backend()
    app.state.state_db_path = db
    app.include_router(play_import.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, serato=serato, db=db, tmp=tmp_path, published=published)


@pytest.mark.requirement("DJIMPORT-15634")
def test_dry_run_reports_the_clis_counts_and_writes_nothing(env: SimpleNamespace) -> None:
    """[if] the route runs a dry run over a Serato folder matching two tracks [then] it answers the CLI report's counts and state.db gains no track_played event, [else stop]."""
    res = env.client.post(URL, json={"source": str(env.serato), "dry_run": True})

    assert res.status_code == 200, res.text
    conn = state_db.open_rw(env.db)
    try:
        cli = library_import.import_serato_history(conn, env.serato, dry_run=True).to_dict()
    finally:
        conn.close()
    cli.pop("duration_s")
    assert res.json() == cli
    assert res.json()["plays_written"] == 2
    assert _played_events(env.db) == 0
    assert env.published == []


@pytest.mark.requirement("DJIMPORT-15634")
def test_a_real_run_adds_two_plays_once_and_publishes_plays(env: SimpleNamespace) -> None:
    """[if] the route runs with dry_run false and then again [then] the first adds two plays and publishes library.changed plays and the second counts both as already logged, [else stop]."""
    body = {"source": str(env.serato), "dry_run": False}

    first = env.client.post(URL, json=body).json()
    assert (first["plays_written"], first["plays_already_logged"]) == (2, 0)
    assert _played_events(env.db) == 2
    assert [(topic, payload["kind"]) for topic, payload in env.published] == [("library.changed", "plays")]

    again = env.client.post(URL, json=body).json()
    assert (again["plays_written"], again["plays_already_logged"]) == (0, 2)
    assert _played_events(env.db) == 2
    assert len(env.published) == 1


@pytest.mark.requirement("DJIMPORT-15634")
def test_a_relative_or_missing_source_is_refused_and_writes_nothing(env: SimpleNamespace) -> None:
    """[if] source is relative or has no Serato history folder [then] the route answers 422 SOURCE_NOT_ABSOLUTE or 404 SERATO_HISTORY_NOT_FOUND and writes nothing, [else stop]."""
    relative = env.client.post(URL, json={"source": "_Serato_", "dry_run": False})
    assert relative.status_code == 422
    assert relative.json()["detail"]["code"] == "SOURCE_NOT_ABSOLUTE"

    missing = env.client.post(URL, json={"source": str(env.tmp / "nowhere"), "dry_run": False})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "SERATO_HISTORY_NOT_FOUND"

    assert _played_events(env.db) == 0
    assert env.published == []
