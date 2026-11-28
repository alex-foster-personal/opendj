"""Pin the statements an unfiltered ``list_tracks`` walk issues (#15765).

Parent #9728 (LIBM-120 L2): an unfiltered listing walk runs one base tracks
SELECT and one field pass per page, never a second scan loop. Main already
behaves that way; this guard keeps a later edit to the scan loop from
bringing the 6.9 s walk back without a red test. Every statement runs
against a real ``state.db``; ``trace_sqlite`` only observes.

[if] a walk page issues two base or field selects, or loses or reorders a stable_id [then] these tests fail, [else stop].

Each ``list_tracks`` call is traced on its own, so a page that issues two
base selects fails even when another page issues none.

Regression lines:
  * if an unfiltered list_tracks page issues two base tracks selects then broken
  * if the track_effective field read runs per row instead of per 500-id chunk then broken
  * if the walk drops, duplicates or reorders a stable_id then broken
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.webui.server.backend import TrackFilter
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.webui.sql_trace import statement_shapes, trace_sqlite

pytestmark = [pytest.mark.requirement("LIBM-120")]

ROWS = 2_000
PAGE = 500
ISO = "2026-04-17T10:00:00.000000Z"


@dataclass(frozen=True)
class PageTrace:
    """One ``list_tracks`` call: the ids it returned and what it asked sqlite."""

    ids: list[str]
    base_selects: list[str]
    field_selects: list[str]
    statements: list[str]


@pytest.fixture
def walk_state_db(tmp_path: Path) -> Path:
    """A ``state.db`` with ROWS live tracks, each carrying one bpm field."""
    db_path = tmp_path / "state.db"
    conn = state_db.open_rw(db_path)
    try:
        conn.executemany(
            "INSERT INTO tracks(stable_id, stable_id_tier, title, "
            "  artists_json, album, isrc, duration_ms, file_path, "
            "  content_hash, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    _sid(i),
                    "inferred",
                    f"Track {i}",
                    json.dumps(["Artist"]),
                    "Album",
                    None,
                    240_000,
                    str(tmp_path / f"t{i}.mp3"),
                    None,
                    ISO,
                    ISO,
                )
                for i in range(ROWS)
            ],
        )
        conn.executemany(
            "INSERT INTO track_fields(stable_id, field_name, value_json, "
            "  source, confidence, modified_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [(_sid(i), "bpm", json.dumps(120.0 + i % 10), "rekordbox", 1.0, ISO) for i in range(ROWS)],
        )
        if conn.in_transaction:
            conn.commit()
    finally:
        conn.close()
    return db_path


# -----


def _sid(i: int) -> str:
    return f"sid-{i:05d}"


def _is_base_select(sql: str) -> bool:
    return "FROM tracks WHERE deleted_at IS NULL" in sql and "ORDER BY stable_id LIMIT" in sql


def _is_field_select(sql: str) -> bool:
    return "FROM track_effective" in sql and "stable_id IN (" in sql


def _walk_with_trace(backend: SqliteBackend) -> list[PageTrace]:
    pages: list[PageTrace] = []
    cursor: str | None = None
    for _ in range(ROWS // PAGE + 2):
        with trace_sqlite() as trace:
            page = backend.list_tracks(TrackFilter(limit=PAGE, cursor=cursor))
        assert trace.untraced == [], f"connections closed before tracing: {trace.untraced}"
        sqls = [sql for _, sql in trace.statements]
        pages.append(
            PageTrace(
                ids=[t.stable_id for t in page.items],
                base_selects=[s for s in sqls if _is_base_select(s)],
                field_selects=[s for s in sqls if _is_field_select(s)],
                statements=sqls,
            )
        )
        if page.next_cursor is None:
            return pages
        cursor = page.next_cursor
    pytest.fail(f"walk did not end within {ROWS // PAGE + 2} pages")


def _shapes(page: PageTrace) -> str:
    return "\n".join(f"{n}x {shape}" for shape, n in statement_shapes(page.statements).items())


# -----


def test_unfiltered_walk_issues_one_base_select_per_page(walk_state_db: Path) -> None:
    pages = _walk_with_trace(SqliteBackend(walk_state_db))

    assert len(pages) in (ROWS // PAGE, ROWS // PAGE + 1), f"walk took {len(pages)} pages"
    if len(pages) == ROWS // PAGE + 1:
        assert pages[-1].ids == [], "only one empty trailing page is allowed"
    for n, page in enumerate(pages):
        assert len(page.base_selects) == 1, (
            f"page {n} issued {len(page.base_selects)} base tracks selects:\n{_shapes(page)}"
        )
        if page.ids:
            assert len(page.ids) == PAGE, f"page {n} returned {len(page.ids)} rows, not {PAGE}"


def test_unfiltered_walk_reads_fields_once_per_nonempty_page(walk_state_db: Path) -> None:
    pages = _walk_with_trace(SqliteBackend(walk_state_db))

    for n, page in enumerate(pages):
        expected = 1 if page.ids else 0
        assert len(page.field_selects) == expected, (
            f"page {n} ({len(page.ids)} rows) issued {len(page.field_selects)} "
            f"track_effective selects, expected {expected}:\n{_shapes(page)}"
        )
        for sql in page.field_selects:
            assert sql.count("'sid-") == PAGE, f"page {n} field select did not carry one {PAGE}-id chunk"
    assert sum(len(p.field_selects) for p in pages) == ROWS // PAGE


def test_unfiltered_walk_returns_every_id_once_in_order(walk_state_db: Path) -> None:
    pages = _walk_with_trace(SqliteBackend(walk_state_db))

    ids = [sid for page in pages for sid in page.ids]
    assert len(ids) == ROWS
    assert ids == sorted(set(ids))
    assert ids == [_sid(i) for i in range(ROWS)]
