"""The rekordbox meta read for a page seeks its ids, not the library (LIBM-130).

[if] a page's djmdContent read walks every live row [then] fail, [else stop].

Found at 10k (Sat 26 Sep 2026, lead from the coordinator on cad91e688):
``bulk_rb_meta`` runs twice per listing request, and its djmdContent query
filtered ``c.ID IN (...) AND c.rb_local_deleted = 0``. Real rekordbox master
dbs index ``rb_local_deleted`` and carry no ``sqlite_stat1``, so sqlite chose
that index over the ID key and walked every live row for each page: 5.80 ms
against 1.51 ms per 500-id page on a 10,138-row master, identical rows. The
unary ``+`` takes the column off the index and the planner seeks the ids.

The master is the checksum-verified ``rekordbox.manifest.json`` fixture,
hydrated through production ``ingest_rb`` into ``MDT_DATA_DIR`` (no pyrekordbox
schema fabrication or captured index DDL). The plan is read from the SQL the
REAL function ran, captured by the audit-hook tracer, so a query rewritten
elsewhere is seen. ``bulk_rb_meta`` runs in a child process that finds the
fixture through the production ``MDT_DATA_DIR`` contract (``listing_probe``),
so no adapter setting is rebound.

Regression one-liners:
  - if bulk_rb_meta's djmdContent read plans onto the rb_local_deleted index then broken
  - if the library wheel's genre read plans onto the rb_local_deleted index then broken
  - if any app query filters ID IN (...) with a bare rb_local_deleted = 0 then broken
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from apps.library_wheel.query import _load_genre_and_play_count
from apps.shared.hashing import sha256_file
from apps.shared.state.ingest import rekordbox as rb_ingest
from tests.support.root_conftest import RB_FIXTURE_MANIFEST, hydrate_mdt_data_dir_from_rb_ingest
from tests.webui.listing_probe import run_probe
from tests.webui.sql_trace import trace_sqlite

pytestmark = [
    pytest.mark.requirement("LIBM-130"),
    pytest.mark.requirement("LIBM-12651"),
]

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE = 50
PK_SEEK = "sqlite_autoindex_djmdContent_1 (ID=?)"
CONTENT_DELETED_INDEX = "djmd_content_rb_local_deleted"
GENRE_DELETED_INDEX = "djmd_genre_rb_local_deleted"
#: ``ID IN (...)`` then a bare (index-eligible) rb_local_deleted equality.
BARE_DELETED_AFTER_ID_IN = re.compile(r"\bID IN \(\{\w+\}\)\s+AND\s+(?!\+)(?:\w+\.)?rb_local_deleted\s*=\s*0")


def _content_plan(master: Path, sql: str) -> str:
    conn = sqlite3.connect(master)
    try:
        return " | ".join(row[3] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}"))
    finally:
        conn.close()


def _live_content_rows(master: Path) -> int:
    conn = sqlite3.connect(f"file:{master}?mode=ro", uri=True)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM djmdContent WHERE rb_local_deleted = 0").fetchone()[0])
    finally:
        conn.close()


def _djmd_content_statement(statements: list[tuple[str, str]]) -> str:
    matches = [sql for _thread, sql in statements if "FROM djmdContent c" in sql]
    assert len(matches) == 1, f"expected one djmdContent read, traced {len(matches)}"
    return matches[0]


def _vendor_ids_for_page(data_dir: Path, limit: int = PAGE) -> list[str]:
    state_path = data_dir / "state" / "state.db"
    conn = sqlite3.connect(state_path)
    try:
        rows = conn.execute(
            "SELECT vendor_id FROM track_vendor_ids "
            "WHERE vendor = 'rekordbox' AND deleted_at IS NULL "
            "ORDER BY stable_id LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()
    return [str(row[0]) for row in rows]


@pytest.fixture(scope="module")
def master_db(
    tmp_path_factory: pytest.TempPathFactory, rb_plain_db_path: Path
) -> tuple[Path, list[str], rb_ingest.IngestReport]:
    """``<tmp>/data`` in the MDT_DATA_DIR layout via manifest-locked ingest."""
    root = tmp_path_factory.mktemp("rb-meta-plan")
    rb_copy = root / "rb.db"
    rb_copy.parent.mkdir(parents=True, exist_ok=True)
    rb_copy.write_bytes(rb_plain_db_path.read_bytes())
    return hydrate_mdt_data_dir_from_rb_ingest(rb_copy, root)


def test_guard_runs_only_on_manifest_locked_ingest_fixture(
    master_db: tuple[Path, list[str], rb_ingest.IngestReport],
) -> None:
    """[if] the guard runs [then] it ingests checksum-verified tmp_rb_db, [else stop]."""
    data_dir, stable_ids, report = master_db
    manifest = json.loads(RB_FIXTURE_MANIFEST.read_text(encoding="utf-8"))
    expected = manifest["files"]["master.plain.db"]
    master = data_dir / "master.plain.db"
    assert sha256_file(master) == expected, "master.plain.db must match rekordbox.manifest.json"
    assert report.tracks_inserted + report.tracks_updated + report.tracks_unchanged > 0
    live_rows = _live_content_rows(master)
    assert live_rows > 0, "fixture master carries no live djmdContent rows"
    assert len(stable_ids) == live_rows, f"ingest mapped {len(stable_ids)} of {live_rows} live djmdContent rows"


def test_bulk_rb_meta_seeks_the_page_ids(
    master_db: tuple[Path, list[str], rb_ingest.IngestReport], tmp_path: Path
) -> None:
    """[if] djmdContent plans onto rb_local_deleted [then] fail, [else stop]."""
    data_dir, stable_ids, _report = master_db
    master = data_dir / "master.plain.db"
    page = stable_ids[:PAGE]
    probe = run_probe(data_dir, {"mode": "rb_meta", "ids": page}, tmp_path)
    assert probe["meta_ids"] == sorted(page), "every mapped id must still come back"
    statements = [("probe", sql) for sql in probe["statements"]]
    sql = _djmd_content_statement(statements)
    plan = _content_plan(master, sql)
    assert PK_SEEK in plan and CONTENT_DELETED_INDEX not in plan, plan
    bare = sql.replace("+c.rb_local_deleted", "c.rb_local_deleted")
    assert bare != sql, "the traced statement no longer carries the unary +"
    assert CONTENT_DELETED_INDEX in _content_plan(master, bare), "fixture no longer reproduces the defect"


def test_library_wheel_genre_read_seeks_the_page_ids(
    master_db: tuple[Path, list[str], rb_ingest.IngestReport],
) -> None:
    """[if] the wheel genre read plans onto rb_local_deleted [then] fail, [else stop]."""
    data_dir, _stable_ids, _report = master_db
    master = data_dir / "master.plain.db"
    vendor_ids = _vendor_ids_for_page(data_dir)
    assert vendor_ids, "ingest must leave rekordbox vendor mappings"
    with trace_sqlite() as trace:
        conn = sqlite3.connect(master)
        conn.row_factory = sqlite3.Row
        try:
            genres = _load_genre_and_play_count(conn, vendor_ids)
        finally:
            conn.close()
    assert set(genres) == set(vendor_ids)
    sql = _djmd_content_statement(trace.statements)
    plan = _content_plan(master, sql)
    assert PK_SEEK in plan and CONTENT_DELETED_INDEX not in plan, plan
    assert GENRE_DELETED_INDEX not in plan, plan


def test_no_app_query_filters_id_in_with_a_bare_rb_local_deleted() -> None:
    """[if] an app query pairs ID IN with bare rb_local_deleted [then] fail, [else stop]."""
    sources = sorted((REPO_ROOT / "apps").rglob("*.py"))
    assert len(sources) > 100, f"scanned only {len(sources)} files: wrong root?"
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{text.count(chr(10), 0, match.start()) + 1}"
        for path in sources
        for text in [path.read_text(encoding="utf-8")]
        for match in BARE_DELETED_AFTER_ID_IN.finditer(text)
    ]
    assert not offenders, f"ID IN (...) with an index-eligible rb_local_deleted: {offenders}"
    pre_fix = "WHERE c.ID IN ({placeholders}) AND c.rb_local_deleted = 0"
    assert BARE_DELETED_AFTER_ID_IN.search(pre_fix)
    assert not BARE_DELETED_AFTER_ID_IN.search("WHERE ID IN ({marks}) AND +rb_local_deleted = 0")


def test_canonical_fixture_host_missing_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the canonical fixture host is missing [then] fail, [else stop]."""
    from apps.sync.usb.pioneer.fixture_resolver import FixtureNotAvailable
    from tests.support.root_conftest import _fail_closed_missing_fixture

    def _unavailable(_name: str) -> Path:
        raise FixtureNotAvailable("canonical rekordbox fixture host absent (test)")

    monkeypatch.setattr(
        "apps.sync.usb.pioneer.fixture_resolver.fixture_path",
        _unavailable,
    )
    # Exercise the private-checkout path even in a public clone, which skips instead (#17198).
    monkeypatch.setattr("tests.support.public_clone.is_public_clone", lambda *_a, **_k: False)
    monkeypatch.delenv("MDT_ALLOW_MISSING_FIXTURES", raising=False)
    with pytest.raises(BaseException) as raised:
        try:
            from apps.sync.usb.pioneer.fixture_resolver import fixture_path

            fixture_path("rekordbox")
        except FixtureNotAvailable as exc:
            _fail_closed_missing_fixture(f"Rekordbox fixture host not available: {exc}")
    assert "MDT_ALLOW_MISSING_FIXTURES" in str(raised.value)
