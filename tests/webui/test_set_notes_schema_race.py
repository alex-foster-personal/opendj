"""Set-notes schema migration under two first openers (nightly run 48695521557).

[if] two connections migrate a fresh state.db at once [then] both succeed with one meta row, [else stop].
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.set_notes import schema
from apps.shared.state import db as state_db
from tests.webui.set_notes_test_db import init_empty_state_db

pytestmark = pytest.mark.requirement("SETNOTE-6340c")


def test_a_peer_migrating_between_the_version_read_and_the_insert_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a peer migrates after our first version read [then] we see its row and insert none, [else stop]."""
    db = tmp_path / "state.db"
    init_empty_state_db(db)

    real_current = schema._current_version
    fired = False

    def stale_first_read(conn: sqlite3.Connection) -> int:
        nonlocal fired
        if fired:
            return real_current(conn)
        fired = True
        seen = real_current(conn)
        peer = state_db.open_rw(db)
        try:
            schema.apply_set_notes_migrations(peer)
        finally:
            peer.close()
        return seen

    monkeypatch.setattr(schema, "_current_version", stale_first_read)

    conn = state_db.open_rw(db)
    try:
        assert schema.apply_set_notes_migrations(conn) == schema.SCHEMA_VERSION
        rows = conn.execute("SELECT version FROM set_notes_schema_meta").fetchall()
        assert rows == [(schema.SCHEMA_VERSION,)]
    finally:
        conn.close()
