"""Read-only set planning for whole-library rekordbox XML export (issue #16596).

Only source descriptors are retained; memberships stream from the caller's snapshot.
Optional v1 snapshots and v2 routes are read without applying their migrations.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, replace

from apps.adapters.rekordbox_xml.writer import XmlNode

_SNAPSHOT = (
    "SELECT t.rowid FROM playlist_set_entries e JOIN tracks t ON t.stable_id = e.stable_id "
    "WHERE e.set_id = ? AND t.deleted_at IS NULL AND COALESCE(t.file_path, '') <> '' AND NOT ("
    "t.file_path GLOB 'spotify:*' OR t.file_path GLOB 'tidal:*' OR "
    "t.file_path GLOB 'http://*' OR t.file_path GLOB 'https://*') ORDER BY e.position, e.id"
)
_ROUTE = (
    "SELECT t.rowid FROM playlist_set_parts p "
    "JOIN playlist_component_entries e ON e.component_id = p.component_id "
    "JOIN tracks t ON t.stable_id = e.stable_id "
    "WHERE p.set_id = ? AND t.deleted_at IS NULL AND COALESCE(t.file_path, '') <> '' AND NOT ("
    "t.file_path GLOB 'spotify:*' OR t.file_path GLOB 'tidal:*' OR "
    "t.file_path GLOB 'http://*' OR t.file_path GLOB 'https://*') ORDER BY p.position, e.position"
)


@dataclass(frozen=True)
class SetEntries:
    sql: str
    source_id: str | int
    count: int

    def iter_entries(self, conn: sqlite3.Connection) -> Iterator[int]:
        cursor = conn.execute(self.sql, (self.source_id,))
        while batch := cursor.fetchmany(500):
            for (rowid,) in batch:
                yield int(rowid)


@dataclass(frozen=True)
class _Set:
    parent: str | None
    name: str
    source: str
    source_id: str | int
    sql: str


def _performance_sets(conn: sqlite3.Connection) -> list[_Set]:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "playlist_sets" not in tables:
        if tables & {"playlist_set_entries", "playlist_set_parts", "playlist_component_entries"}:
            raise sqlite3.OperationalError("set entry schema requires playlist_sets")
        return []
    if "playlist_set_entries" not in tables:
        raise sqlite3.OperationalError("playlist_sets requires playlist_set_entries")
    route_tables = {"playlist_set_parts", "playlist_component_entries"}
    if tables & route_tables and not route_tables <= tables:
        raise sqlite3.OperationalError("incomplete playlist set route schema")
    routed = (
        {r[0] for r in conn.execute("SELECT DISTINCT set_id FROM playlist_set_parts")}
        if route_tables <= tables
        else set()
    )
    return [
        _Set(parent, name, "snapshot", sid, _ROUTE if sid in routed else _SNAPSHOT)
        for sid, parent, name in conn.execute("SELECT id, playlist_id, name FROM playlist_sets")
    ]


def _leaves(tree: tuple[XmlNode, ...]) -> Iterator[XmlNode]:
    for node in tree:
        if node.is_folder:
            yield from _leaves(node.children)
        else:
            yield node


def _unique(name: str, occupied: set[str]) -> str:
    candidate = name
    suffix = 2
    while candidate in occupied:
        candidate = f"{name} ({suffix})"
        suffix += 1
    occupied.add(candidate)
    return candidate


def _sets_folder(tree: tuple[XmlNode, ...]) -> XmlNode:
    return next(
        (n for n in tree if n.name == "Sets" and n.is_folder),
        XmlNode(key="", name="Sets", is_folder=True),
    )


def _attach_folder(tree: tuple[XmlNode, ...], original: XmlNode, children: list[XmlNode]) -> tuple[XmlNode, ...]:
    folder = replace(original, children=tuple(children))
    if original in tree:
        return tuple(folder if n is original else n for n in tree)
    # Preserve a user playlist called Sets under an export-only unambiguous name.
    root_names = {n.name for n in tree}
    roots = tuple(replace(n, name=_unique("Sets (playlist)", root_names)) if n.name == "Sets" else n for n in tree)
    return (*roots, folder)


def add_set_playlists(
    conn: sqlite3.Connection,
    tree: tuple[XmlNode, ...],
    legacy_sql: str,
) -> tuple[tuple[XmlNode, ...], dict[str, SetEntries], int]:
    """Attach eligible sets after validating the ordinary tree; count invalid parents."""
    sets = _performance_sets(conn)
    sets.extend(
        _Set(parent, name, "legacy", sid, legacy_sql)
        for sid, parent, name in conn.execute(
            "SELECT playlist_id, parent_id, name FROM playlists WHERE kind = 'set' AND deleted_at IS NULL"
        )
    )
    parents: dict[str | None, tuple[int, str]] = {
        node.key: (index, node.name) for index, node in enumerate(_leaves(tree))
    }
    eligible = [s for s in sets if s.parent in parents]
    orphans = len(sets) - len(eligible)
    if not eligible:
        return tree, {}, orphans
    eligible.sort(key=lambda s: (parents[s.parent][0], s.name, s.source, s.source_id))
    # Tombstoned rows still own their ids; reserve them without exporting them.
    keys = {r[0] for r in conn.execute("SELECT playlist_id FROM playlists")}
    sources: dict[str, SetEntries] = {}
    destination = _sets_folder(tree)
    children = list(destination.children)
    names = {n.name for n in children}
    for item in eligible:
        key = _unique("__rekordbox_set__", keys)
        count = int(conn.execute("SELECT COUNT(*) FROM (" + item.sql + ")", (item.source_id,)).fetchone()[0])
        sources[key] = SetEntries(item.sql, item.source_id, count)
        name = _unique(f"{parents[item.parent][1]} • {item.name}", names)
        children.append(XmlNode(key=key, name=name, is_folder=False, entry_count=count))
    return _attach_folder(tree, destination, children), sources, orphans
