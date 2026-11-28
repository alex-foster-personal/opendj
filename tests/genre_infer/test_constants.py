"""Shared genre-infer limits stay stable for SQLite chunking and API caps."""

from __future__ import annotations

from apps.genre_infer import service
from apps.genre_infer.constants import SQL_IN_CLAUSE_CHUNK


def test_sql_in_clause_chunk_matches_api_batch_ceiling() -> None:
    """[if] genre-infer chunks SQLite IN lists [then] the chunk matches MAX_IDS, [else stop]."""
    assert SQL_IN_CLAUSE_CHUNK == 500
    assert service.MAX_IDS == SQL_IN_CLAUSE_CHUNK
