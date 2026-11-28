"""Issue #15621: the rekordbox ingest keeps playlist folders and parents.

[if] a rekordbox library with folders is ingested [then] the state db holds the folder rows as kind folder and each child under its folder, [else stop].
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.ingest import rekordbox as rb_ingest
from apps.shared.state.writer import StateWriter, compute_playlist_id

pytestmark = pytest.mark.requirement("LIBORG-16006")


def _pl(rb_id: str, name: str, parent: str = "root", attribute: int = 0) -> SimpleNamespace:
    return SimpleNamespace(ID=rb_id, Name=name, ParentID=parent, Attribute=attribute, Songs=[])


VIVA = _pl("10", "Viva 26", attribute=1)
VIOLINS = _pl("11", "Violins", parent="10")
HARD = _pl("12", "Hard", parent="10")
CLASSICS = _pl("13", "Old Skool Classics")


class _FakeRbDb:
    """Stand-in for ``pyrekordbox.Rekordbox6Database``: playlists only, no tracks or cues."""

    def __init__(self, playlists: list[SimpleNamespace]) -> None:
        self._playlists = playlists

    def get_playlist(self) -> list[SimpleNamespace]:
        return list(self._playlists)

    def get_cue(self) -> list[object]:
        return []

    def close(self) -> None:
        return None


@pytest.fixture
def writer_and_conn(tmp_path: Path) -> Iterator[tuple[StateWriter, sqlite3.Connection]]:
    conn = state_db.open_rw(tmp_path / "state.db")
    w = StateWriter(conn, bus=FakeEventBus(), actor="ingest-rb-folders")
    try:
        yield w, conn
    finally:
        w.close()
        conn.close()


def _ingest(monkeypatch: pytest.MonkeyPatch, writer: StateWriter, playlists: list[SimpleNamespace]) -> None:
    import pyrekordbox

    monkeypatch.setattr(pyrekordbox, "Rekordbox6Database", lambda *a, **k: _FakeRbDb(playlists), raising=False)
    monkeypatch.setattr(rb_ingest, "_rb_rows", lambda _rb: iter([]))
    rb_ingest.ingest_rb(writer, Path("/unused/rb.db"), dry_run=False)


def _org(conn: sqlite3.Connection, rb_id: str) -> tuple[str | None, str]:
    row = conn.execute(
        "SELECT parent_id, kind FROM playlists WHERE playlist_id = ?", (compute_playlist_id("rekordbox", rb_id),)
    ).fetchone()
    return row[0], row[1]


def test_folders_and_their_children_are_kept(
    monkeypatch: pytest.MonkeyPatch, writer_and_conn: tuple[StateWriter, sqlite3.Connection]
) -> None:
    """[if] Viva 26 is not a folder holding Violins and Hard, or a root list gets a parent [then] the sidebar shows rekordbox flat, [else stop]."""
    writer, conn = writer_and_conn
    _ingest(monkeypatch, writer, [VIVA, VIOLINS, HARD, CLASSICS])
    viva_id = compute_playlist_id("rekordbox", "10")
    assert _org(conn, "10") == (None, "folder")
    assert _org(conn, "11") == (viva_id, "playlist")
    assert _org(conn, "12") == (viva_id, "playlist")
    assert _org(conn, "13") == (None, "playlist")


def test_a_re_ingest_backfills_a_flat_library_without_duplicates(
    monkeypatch: pytest.MonkeyPatch, writer_and_conn: tuple[StateWriter, sqlite3.Connection]
) -> None:
    """[if] a library ingested flat before keeps no parents on the next run, or a playlist is duplicated [then] the backfill is broken, [else stop]."""
    writer, conn = writer_and_conn
    flat = [SimpleNamespace(**{**vars(p), "ParentID": "root", "Attribute": 0}) for p in (VIVA, VIOLINS, HARD, CLASSICS)]
    _ingest(monkeypatch, writer, flat)
    assert _org(conn, "11") == (None, "playlist")
    _ingest(monkeypatch, writer, [VIVA, VIOLINS, HARD, CLASSICS])
    _ingest(monkeypatch, writer, [VIVA, VIOLINS, HARD, CLASSICS])
    viva_id = compute_playlist_id("rekordbox", "10")
    assert _org(conn, "10") == (None, "folder")
    assert _org(conn, "11") == (viva_id, "playlist")
    assert conn.execute("SELECT COUNT(*) FROM playlists WHERE vendor = 'rekordbox'").fetchone()[0] == 4


def test_an_unknown_parent_stays_at_the_root(
    monkeypatch: pytest.MonkeyPatch, writer_and_conn: tuple[StateWriter, sqlite3.Connection]
) -> None:
    """[if] a ParentID that is not in the db fails the run or places the row [then] one bad row breaks the ingest, [else stop]."""
    writer, conn = writer_and_conn
    _ingest(monkeypatch, writer, [VIVA, _pl("14", "Lost", parent="999")])
    assert _org(conn, "14") == (None, "playlist")
    assert _org(conn, "10") == (None, "folder")


def test_reversed_nested_folders_re_ingest_commits(
    monkeypatch: pytest.MonkeyPatch, writer_and_conn: tuple[StateWriter, sqlite3.Connection]
) -> None:
    """[if] reversing two nested rekordbox folders fails or rolls back the re-ingest [then] broken, [else stop]."""
    writer, conn = writer_and_conn
    folder_a, folder_b, child = (
        _pl("20", "A", attribute=1),
        _pl("21", "B", parent="20", attribute=1),
        _pl("22", "P", parent="21"),
    )
    _ingest(monkeypatch, writer, [folder_a, folder_b, child])
    a_id, b_id = compute_playlist_id("rekordbox", "20"), compute_playlist_id("rekordbox", "21")
    assert _org(conn, "21") == (a_id, "folder")
    reversed_tree = [_pl("20", "A", parent="21", attribute=1), _pl("21", "B", attribute=1), child, _pl("23", "N")]
    _ingest(monkeypatch, writer, reversed_tree)
    assert _org(conn, "21") == (None, "folder")
    assert _org(conn, "20") == (b_id, "folder")
    assert _org(conn, "22") == (b_id, "playlist")
    assert _org(conn, "23") == (None, "playlist")


def test_a_refused_placement_skips_only_that_row(
    monkeypatch: pytest.MonkeyPatch, writer_and_conn: tuple[StateWriter, sqlite3.Connection]
) -> None:
    """[if] one refused placement rolls back the whole ingest [then] broken, [else stop]."""
    from apps.shared.state import library_org

    writer, conn = writer_and_conn
    _ingest(monkeypatch, writer, [VIVA, VIOLINS, HARD, CLASSICS])
    viva_id, classics_id = compute_playlist_id("rekordbox", "10"), compute_playlist_id("rekordbox", "13")
    library_org.organize_playlist(
        writer, "user", classics_id, {"kind": "set", "parent_id": viva_id, "set_status": "draft"}
    )
    classics_folder = SimpleNamespace(**{**vars(CLASSICS), "Attribute": 1})
    _ingest(monkeypatch, writer, [VIVA, VIOLINS, HARD, classics_folder, _pl("15", "N")])
    assert writer._abort_error is None
    assert _org(conn, "15") == (None, "playlist")
    assert _org(conn, "11") == (viva_id, "playlist")
    assert _org(conn, "13") == (viva_id, "set")
