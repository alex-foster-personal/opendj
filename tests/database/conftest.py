"""Shared fixtures for ``tests/database``.

Mirrors ``tests/shared/state/conftest.py`` -- every test that needs a state
DB gets a fresh file under ``tmp_path``, migrated to the current
``SCHEMA_VERSION`` by :func:`apps.shared.state.db.open_rw`.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.shared.state import db as state_db


@pytest.fixture
def state_db_path(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


@pytest.fixture
def state_conn(state_db_path: Path):
    conn = state_db.open_rw(state_db_path)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def tiny_db(tmp_path: Path) -> Path:
    """A two-table database with a real foreign key between them."""
    path = tmp_path / "state.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE users (
            google_sub TEXT PRIMARY KEY,
            email TEXT NOT NULL
        );
        CREATE TABLE auth_sessions (
            session_token_sha256 TEXT PRIMARY KEY,
            google_sub TEXT NOT NULL
                REFERENCES users(google_sub) ON DELETE CASCADE
        );
        INSERT INTO users VALUES ('sub-1', 'a@example.com');
        """
    )
    conn.commit()
    conn.close()
    return path
