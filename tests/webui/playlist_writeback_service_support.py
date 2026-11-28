"""Shared assertion helper for playlist writeback service tests. Not a test module."""

from __future__ import annotations

import sqlite3

import pytest


def _assert_connection_closed(connection: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
