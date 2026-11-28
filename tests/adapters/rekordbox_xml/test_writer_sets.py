"""Set export acceptance through real SQLite, XML and persisted re-import.

fixtures/library_sets.xml is a new synthetic golden for make_set_library; no
vendor library or existing locked fixture is changed by these tests.
[if] saved sets export [then] ordered playlists survive XML re-import, [else stop].
"""

from __future__ import annotations

import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from apps.adapters.library_import import ingest_library
from apps.adapters.rekordbox_xml.reader import read_rekordbox_xml
from apps.shared.playlist_sets.schema import apply_playlist_set_migrations
from apps.shared.state.db import open_rw
from apps.shared.state.writer import StateWriter
from tests.adapters.rekordbox_xml.export_fixtures import (
    NOW,
    add_members,
    add_node,
    add_raw_track,
    add_set,
    add_tracks,
    delete_tracks,
    make_db,
    make_set_library,
)
from tests.adapters.rekordbox_xml.test_writer_collection import _export, _plan

pytestmark = pytest.mark.requirement("LIBM-17077")
# Each test carries its own acceptance intent below.


def _playlists(out: Path) -> dict[str, list[str]]:
    root = ET.parse(out).getroot()
    return {
        n.attrib["Name"]: [t.attrib["Key"] for t in n.findall("TRACK")]
        for n in root.iter("NODE")
        if n.get("Type") == "1"
    }


def _assert_counts(root: ET.Element) -> None:
    for node in root.iter("NODE"):
        folder = node.get("Type") == "0"
        assert int(node.attrib["Count" if folder else "Entries"]) == len(node.findall("NODE" if folder else "TRACK"))


def test_golden_sets_and_comments(tmp_path: Path) -> None:
    """[if] P has saved sets [then] Sets holds ordered plain playlists, [else stop]."""
    db, _ = make_set_library(tmp_path)
    export = _plan(db)
    assert (export.playlist_count, export.skipped_orphaned_sets) == (4, 0)
    out = tmp_path / "out.xml"
    out.write_bytes(b"".join(export.iter_bytes()))
    assert out.read_bytes() == (Path(__file__).parent / "fixtures/library_sets.xml").read_bytes()
    assert _playlists(out) == {
        "P": ["2", "1"],
        "P • Fri": ["3", "2"],
        "P • Legacy": ["2", "3", "1"],
        "P • Sat": ["1", "3"],
    }
    root = ET.parse(out).getroot()
    first = root.find("COLLECTION/TRACK")
    assert first is not None
    assert first.get("Comments") == "Mix <soft> & bright • café"
    collection = root.find("COLLECTION")
    assert collection is not None
    assert collection.get("Entries") == "3"
    assert len({t.get("TrackID") for t in collection}) == 3
    _assert_counts(root)
    sets = root.find("PLAYLISTS/NODE/NODE[@Name='Sets']")
    assert sets is not None
    assert [n.get("Name") for n in sets] == ["P • Fri", "P • Legacy", "P • Sat"]


@pytest.mark.parametrize("installed", [False, True])
def test_no_sets_has_no_synthetic_folder(tmp_path: Path, installed: bool) -> None:
    """[if] no sets exist [then] no synthetic Sets folder is emitted, [else stop]."""
    db = make_db(tmp_path)
    if installed:
        with open_rw(db, apply_schema=False) as conn:
            apply_playlist_set_migrations(conn)
    assert _plan_and_names(db) == ([], 0)
    add_node(db, "f", "Sets", "folder", None, 0)
    assert _plan_and_names(db) == (["Sets"], 0)


def _plan_and_names(db: Path) -> tuple[list[str], int]:
    export = _plan(db)
    try:
        return [n.name for n in export.tree], export.skipped_orphaned_sets
    finally:
        export.close()


def test_orphans_skipped_not_refused(tmp_path: Path) -> None:
    """[if] a set has no live playlist parent [then] skip and count it, [else stop]."""
    db = make_db(tmp_path)
    add_node(db, "deleted", "Deleted", "playlist", None, 0)
    add_node(db, "folder", "Folder", "folder", None, 1)
    with open_rw(db, apply_schema=False) as conn:
        conn.execute("UPDATE playlists SET deleted_at = ? WHERE playlist_id = ?", (NOW, "deleted"))
    for parent in ["deleted", "missing", "folder"]:
        add_set(db, parent, parent, [])
        add_node(db, f"s-{parent}", parent, "set", parent, 0)
    add_node(db, "null", "No parent", "set", None, 0)
    add_node(db, "dead-set", "Deleted set", "set", None, 1)
    with open_rw(db, apply_schema=False) as conn:
        conn.execute("UPDATE playlists SET deleted_at = ? WHERE playlist_id = ?", (NOW, "dead-set"))
    assert _plan_and_names(db) == (["Folder"], 7)


def _route(db: Path, sid: int, parts: list[list[str]]) -> None:
    with open_rw(db, apply_schema=False) as conn:
        for index, tracks in enumerate(parts):
            cursor = conn.execute(
                "INSERT INTO playlist_components(playlist_id, name, slot, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("borrowed", f"{sid}-{index}", "main", NOW, NOW),
            )
            cid = cursor.lastrowid
            conn.executemany(
                "INSERT INTO playlist_component_entries(component_id, position, stable_id) VALUES (?, ?, ?)",
                [(cid, pos, track) for pos, track in enumerate(tracks)],
            )
            conn.execute(
                "INSERT INTO playlist_set_parts(set_id, position, component_id) VALUES (?, ?, ?)",
                (sid, index, cid),
            )


def test_route_order_repeats_and_all_entry_filters(tmp_path: Path) -> None:
    """[if] sets contain routes or filtered tracks [then] order and counts agree, [else stop]."""
    db = make_db(tmp_path)
    ids = add_tracks(db, 4)
    add_node(db, "p", "P", "playlist", None, 0)
    add_members(db, "p", [ids[0]])
    add_raw_track(db, "pathless", "")
    for i, uri in enumerate(["spotify:x", "tidal:x", "http://example.invalid/x", "https://example.invalid/x"]):
        add_raw_track(db, f"uri{i}", uri)
    delete_tracks(db, {ids[3]: "user"})
    filtered = [ids[3], "pathless", "uri0", "uri1", "uri2", "uri3"]
    sid = add_set(db, "p", "Route", [ids[0]])
    _route(db, sid, [[ids[2], *filtered, ids[1]], [ids[2]]])
    empty = add_set(db, "p", "Empty route", [ids[0]])
    _route(db, empty, [filtered])
    add_set(db, "p", "Snapshot", [ids[1], *filtered, ids[2]])
    add_node(db, "s", "Legacy", "set", "p", 0)
    add_members(db, "s", [ids[0], ids[1], *filtered, ids[2]])
    with open_rw(db, apply_schema=False) as conn:
        conn.execute(
            "UPDATE playlist_memberships SET deleted_at = ? WHERE playlist_id = ? AND stable_id = ?", (NOW, "s", ids[0])
        )
        conn.execute(
            "UPDATE playlist_memberships SET order_key = ? WHERE playlist_id = ? AND stable_id = ?",
            ("00000000", "s", ids[2]),
        )
    assert _playlists(_export(db, tmp_path / "out.xml")) == {
        "P": ["1"],
        "P • Route": ["3", "2", "3"],
        "P • Empty route": [],
        "P • Snapshot": ["2", "3"],
        "P • Legacy": ["3", "2"],
    }


@pytest.mark.parametrize("folder", [True, False])
def test_collision_names_and_source_keys(tmp_path: Path, folder: bool) -> None:
    """[if] names or source ids collide [then] preserve each playlist uniquely, [else stop]."""
    db = make_db(tmp_path)
    ids = add_tracks(db, 3)
    add_node(db, "__rekordbox_set__", "P & <é>", "playlist", None, 0)
    add_members(db, "__rekordbox_set__", [ids[0]])
    deleted_key = "__rekordbox_set__ (2)"
    add_node(db, deleted_key, "Deleted", "playlist", None, 2)
    with open_rw(db, apply_schema=False) as conn:
        conn.execute("UPDATE playlists SET deleted_at = ? WHERE playlist_id = ?", (NOW, deleted_key))
    add_node(db, "root", "Sets", "folder" if folder else "playlist", None, 1)
    if folder:
        add_node(db, "child", "P & <é> • Fri", "playlist", "root", 0)
        add_members(db, "child", [ids[0]])
    else:
        add_node(db, "taken", "Sets (playlist)", "playlist", None, 2)
    add_set(db, "__rekordbox_set__", "Fri", [ids[1]])
    add_node(db, "1", "Fri", "set", "__rekordbox_set__", 0)
    add_members(db, "1", [ids[2]])
    export = _plan(db)
    try:
        assert set(export.set_entries).isdisjoint({"__rekordbox_set__", deleted_key})
    finally:
        export.close()
    out = _export(db, tmp_path / "out.xml")
    parsed = read_rekordbox_xml(out)
    sets = next(p for p in parsed.library.playlists if p.name == "Sets")
    assert [p.name for p in sets.children] == (
        ["P & <é> • Fri", "P & <é> • Fri (2)", "P & <é> • Fri (3)"]
        if folder
        else ["P & <é> • Fri", "P & <é> • Fri (2)"]
    )
    playlists = _playlists(out)
    assert playlists["P & <é>"] == ["1"]
    assert playlists["P & <é> • Fri (2)"] == (["3"] if folder else ["2"])
    if not folder:
        assert "Sets (playlist) (2)" in playlists


def test_real_reimport_persists_plain_playlists(tmp_path: Path) -> None:
    """[if] exported sets are imported [then] their persisted kind is playlist, [else stop]."""
    db, _ = make_set_library(tmp_path)
    out = _export(db, tmp_path / "out.xml")
    parsed = read_rekordbox_xml(out)
    target = tmp_path / "import"
    target.mkdir()
    target_db = make_db(target)
    conn = open_rw(target_db, apply_schema=False)
    try:
        ingest_library(
            StateWriter(conn, actor="test"),
            parsed.library,
            vendor="rekordbox-xml",
            source=str(out),
            resolve_path=lambda p: p,
            dry_run=False,
        )
        rows = conn.execute("SELECT playlist_id, name, kind FROM playlists WHERE name LIKE 'P • %'").fetchall()
        assert len(rows) == 3
        for pid, name, kind in rows:
            assert kind == "playlist"
            members = conn.execute(
                "SELECT t.file_path FROM playlist_memberships m JOIN tracks t ON t.stable_id=m.stable_id "
                "WHERE m.playlist_id=? ORDER BY m.position",
                (pid,),
            ).fetchall()
            original = next(p for p in parsed.library.playlists[1].children if p.name == name)
            paths = {t.track_id: t.file_path for t in parsed.library.tracks}
            assert [m[0] for m in members] == [paths[t] for t in original.track_ids]
        assert conn.execute("SELECT COUNT(*) FROM playlists WHERE kind='set'").fetchone()[0] == 0
        apply_playlist_set_migrations(conn)
        assert conn.execute("SELECT COUNT(*) FROM playlist_sets").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM playlist_set_runs").fetchone()[0] == 0
    finally:
        conn.close()


def test_set_snapshot_survives_concurrent_edits(tmp_path: Path) -> None:
    """[if] sets change after planning [then] streamed entries keep the snapshot, [else stop]."""
    db, ids = make_set_library(tmp_path)
    export = _plan(db)
    with open_rw(db, apply_schema=False) as conn:
        conn.execute("UPDATE playlist_set_entries SET stable_id = ?", (ids[0],))
        conn.execute("UPDATE playlist_memberships SET deleted_at = ? WHERE playlist_id = ?", (NOW, "s"))
    out = tmp_path / "out.xml"
    out.write_bytes(b"".join(export.iter_bytes()))
    assert _playlists(out)["P • Fri"] == ["3", "2"]
    assert _playlists(out)["P • Legacy"] == ["2", "3", "1"]


def test_v1_schema_and_partial_schema_failure(tmp_path: Path) -> None:
    """[if] only v1 is installed [then] read snapshots; broken schemas fail, [else stop]."""
    db = make_db(tmp_path)
    add_node(db, "p", "P", "playlist", None, 0)
    add_set(db, "p", "Fri", [])
    with open_rw(db, apply_schema=False) as conn:
        conn.execute("DROP TABLE playlist_set_parts")
        conn.execute("DROP TABLE playlist_component_entries")
    assert _playlists(_export(db, tmp_path / "out.xml")) == {"P": [], "P • Fri": []}
    with open_rw(db, apply_schema=False) as conn:
        conn.execute("DROP TABLE playlist_set_entries")
    with pytest.raises(sqlite3.OperationalError, match="requires playlist_set_entries"):
        _plan(db)


def test_parent_tree_order_and_shared_parent_names(tmp_path: Path) -> None:
    """[if] different parents share a name [then] sets retain tree order uniquely, [else stop]."""
    db = make_db(tmp_path)
    ids = add_tracks(db, 3)
    for index in [0, 1]:
        add_node(db, f"f{index}", str(index), "folder", None, index)
        add_node(db, f"p{index}", "P", "playlist", f"f{index}", 0)
    add_set(db, "p1", "Fri", [ids[1]])
    add_set(db, "p0", "Fri", [ids[0]])
    add_set(db, "p0", "Fri (2)", [ids[2]])
    assert list(_playlists(_export(db, tmp_path / "out.xml")).items())[-3:] == [
        ("P • Fri", ["1"]),
        ("P • Fri (2)", ["3"]),
        ("P • Fri (3)", ["2"]),
    ]
