"""Issue #15630 (R-FOLD-5): deleting a list deletes its sub-lists and sets.

[if] a folder or list with children is deleted [then] no live list is left under a deleted parent and no track leaves the collection, [else stop].
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from apps.shared.state import library_org
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter, compute_playlist_id

pytestmark = pytest.mark.requirement("LIBORG-16005")

UNDO = "cascade-delete-test"


@pytest.fixture
def writer(state_conn: sqlite3.Connection) -> Iterator[StateWriter]:
    t0 = datetime(2026, 11, 17, 12, 0, 0, tzinfo=UTC)
    counter = {"n": 0}

    def clock() -> datetime:
        counter["n"] += 1
        return t0.replace(microsecond=counter["n"])

    w = StateWriter(state_conn, bus=FakeEventBus(), clock=clock, actor="unit-test")
    try:
        yield w
    finally:
        w.close()


def _track(writer: StateWriter, stable_id: str) -> str:
    writer.upsert_track(
        stable_id=stable_id,
        stable_id_tier="inferred",
        title=f"title-{stable_id[:4]}",
        artists=["artist"],
        album=None,
        isrc=None,
        duration_ms=180_000,
        file_path=None,
    )
    return stable_id


def _list(writer: StateWriter, name: str, tracks: list[str], **org: str) -> str:
    pid = compute_playlist_id("webui", name)
    writer.insert_playlist(playlist_id=pid, name=name, vendor="webui", vendor_pl_id=name)
    writer.set_playlist_memberships(pid, tracks)
    if org:
        library_org.organize_playlist(writer, UNDO, pid, org)
    return pid


def _deleted(conn: sqlite3.Connection, pid: str) -> bool:
    row = conn.execute("SELECT deleted_at FROM playlists WHERE playlist_id = ?", (pid,)).fetchone()
    return row[0] is not None


def _delete_events(writer: StateWriter) -> list[str]:
    return [e.payload["playlist_id"] for e in writer.bus.events if e.kind == "playlist.delete"]


@pytest.fixture
def viva(writer: StateWriter) -> dict[str, str]:
    toxic, lacrimosa, paganini = (_track(writer, c * 40) for c in "tlp")
    folder = _list(writer, "Viva 26", [toxic, lacrimosa, paganini])
    library_org.organize_playlist(writer, UNDO, folder, {"kind": "folder"})
    violins = _list(writer, "Violins", [paganini], parent_id=folder)
    hard = _list(writer, "Hard", [toxic], parent_id=folder)
    friday = _list(writer, "Viva Fri 30 Oct", [lacrimosa], parent_id=folder, kind="set")
    hard_set = _list(writer, "Hard warmup", [toxic], parent_id=hard, kind="set")
    other = _list(writer, "Old Skool Classics", [toxic])
    return {
        "folder": folder,
        "violins": violins,
        "hard": hard,
        "friday": friday,
        "hard_set": hard_set,
        "other": other,
    }


def test_deleting_a_folder_deletes_its_sub_lists_and_sets_and_keeps_every_track(
    writer: StateWriter, state_conn: sqlite3.Connection, viva: dict[str, str]
) -> None:
    """[if] deleting Viva 26 leaves a sub-list or set live under it, or a track leaves the collection [then] orphans show, [else stop]."""
    assert writer.delete_playlist(viva["folder"]) is True
    for key in ("folder", "violins", "hard", "friday", "hard_set"):
        assert _deleted(state_conn, viva[key]), key
    assert not _deleted(state_conn, viva["other"])
    orphans = state_conn.execute(
        "SELECT c.playlist_id FROM playlists c JOIN playlists p ON p.playlist_id = c.parent_id "
        "WHERE c.deleted_at IS NULL AND p.deleted_at IS NOT NULL"
    ).fetchall()
    assert orphans == []
    assert state_conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 3
    assert state_conn.execute("SELECT COUNT(*) FROM tracks WHERE deleted_at IS NOT NULL").fetchone()[0] == 0
    assert sorted(_delete_events(writer)) == sorted(
        viva[k] for k in ("folder", "violins", "hard", "friday", "hard_set")
    )


def test_deleting_a_list_deletes_its_set_and_leaves_its_siblings(
    writer: StateWriter, state_conn: sqlite3.Connection, viva: dict[str, str]
) -> None:
    """[if] deleting Hard leaves its set live or touches its sibling lists [then] the cascade is wrong, [else stop]."""
    writer.delete_playlist(viva["hard"])
    assert _deleted(state_conn, viva["hard"])
    assert _deleted(state_conn, viva["hard_set"])
    for key in ("folder", "violins", "friday", "other"):
        assert not _deleted(state_conn, viva[key]), key


def test_a_list_without_children_deletes_exactly_as_before(
    writer: StateWriter, state_conn: sqlite3.Connection, viva: dict[str, str]
) -> None:
    """[if] a childless delete writes more than its own row, memberships and one event [then] callers see extra deletes, [else stop]."""
    before = state_conn.execute("SELECT MAX(seq) FROM local_changelog").fetchone()[0]
    assert writer.delete_playlist(viva["violins"]) is True
    written = state_conn.execute(
        "SELECT table_name, row_pk FROM local_changelog WHERE seq > ? ORDER BY seq", (before,)
    ).fetchall()
    assert {table for table, _ in written} <= {"playlists", "playlist_memberships"}
    playlist_rows = [pk for table, pk in written if table == "playlists"]
    assert len(playlist_rows) == 1 and viva["violins"] in playlist_rows[0]
    assert _delete_events(writer) == [viva["violins"]]
    for key in ("folder", "hard", "friday", "hard_set", "other"):
        assert not _deleted(state_conn, viva[key]), key
