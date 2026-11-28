"""Numeric limits shared across genre-infer SQLite readers."""

from __future__ import annotations

# SQLite binds too many variables in one IN (...) list; chunk stable_id lists instead.
SQL_IN_CLAUSE_CHUNK = 500

__all__ = ["SQL_IN_CLAUSE_CHUNK"]
