"""Machine-local primary-path projection during CloudSync apply (#16984).

Identity election and track stamps are global; this preference is local.
Legacy paths are retained as stamped, machine-owned locations before collapse.
All writes belong to the caller's transaction, with no nested commit.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from apps.shared.platform_paths import PathMap, load_path_map
from apps.shared.state import locations, sync_stamp

_projection: ContextVar[tuple[str, PathMap] | None] = ContextVar("sync_path_projection", default=None)


@contextmanager
def path_projection_context(*, machine_id: str, path_map: PathMap) -> Iterator[None]:
    """Give a disposable preview snapshot the real receiver's path semantics."""
    token = _projection.set((machine_id, path_map))
    try:
        yield
    finally:
        _projection.reset(token)


@dataclass(frozen=True)
class LocalTrackPaths:
    machine_id: str | None
    path_map: PathMap
    retained_location_ids: list[str] = field(default_factory=list)

    @classmethod
    def for_connection(cls, conn: sqlite3.Connection) -> LocalTrackPaths:
        if (configured := _projection.get()) is not None:
            return cls(*configured)
        filename = next(str(row[2]) for row in conn.execute("PRAGMA database_list") if row[1] == "main")
        if not filename:
            # An unnamed DB has no machine ownership or data-dir configuration.
            return cls(None, PathMap(entries=()))
        data_dir = sync_stamp.data_dir_for_connection(conn)
        return cls(sync_stamp.local_machine_id(conn), load_path_map(data_dir))

    def usable(self, raw: object) -> str | None:
        if not isinstance(raw, str) or not raw:
            return None
        resolved = locations.mapped_audio_path_if_materialised(raw, path_map=self.path_map)
        return str(resolved) if resolved is not None else None

    def choose(
        self,
        conn: sqlite3.Connection,
        survivor: str,
        participants: Sequence[str],
        incoming: object = None,
    ) -> str | None:
        """Keep a usable survivor path, then local locations and participant paths."""
        ids = [survivor, *sorted(set(participants) - {survivor})]
        for stable_id in ids:
            row = conn.execute(
                "SELECT file_path FROM tracks WHERE stable_id=? AND deleted_at IS NULL",
                (stable_id,),
            ).fetchone()
            if stable_id == survivor and row is not None and (path := self.usable(row[0])):
                return path
            if self.machine_id is not None and row is not None:
                local_path = locations.local_audio_path(
                    conn,
                    stable_id,
                    machine_id=self.machine_id,
                    path_map=self.path_map,
                )
                if local_path is not None:
                    return str(local_path)
            elif row is not None and (path := self.usable(row[0])):
                return path
        return self.usable(incoming)

    def retain_legacy(self, conn: sqlite3.Connection, stable_id: str, raw: object = None) -> None:
        """Save actual legacy bytes once; never revive a removed location."""
        if self.machine_id is None:
            return
        row = conn.execute(
            "SELECT file_path FROM tracks WHERE stable_id=? AND deleted_at IS NULL",
            (stable_id,),
        ).fetchone()
        if row is None:
            return
        path = self.usable(raw if raw is not None else row[0])
        if path is None:
            return
        exists = conn.execute(
            "SELECT 1 FROM track_locations WHERE stable_id=? AND machine_id=? AND kind='local' AND file_path=?",
            (stable_id, self.machine_id, path),
        ).fetchone()
        if exists is None:
            # Register this DB's machine only when saving an actual local file.
            if _projection.get() is None:
                sync_stamp.ensure_local_machine(conn)
            location_id = locations.upsert_location(
                conn,
                stable_id=stable_id,
                kind="local",
                file_path=path,
                machine_id=self.machine_id,
            )
            self.retained_location_ids.append(location_id)

    def before_upsert(
        self,
        conn: sqlite3.Connection,
        table: str,
        stable_id: str,
        values: dict[str, object],
        losers: Sequence[str],
    ) -> str | None:
        if table != "tracks" or values.get("deleted_at") is not None:
            return None
        selected = self.choose(conn, stable_id, losers, values.get("file_path"))
        if losers:
            for participant in (stable_id, *losers):
                self.retain_legacy(conn, participant)
        return selected

    def project(self, conn: sqlite3.Connection, survivor: str, selected: str | None) -> None:
        if selected is not None and self.usable(selected) is not None:
            conn.execute("UPDATE tracks SET file_path=? WHERE stable_id=?", (selected, survivor))


def preserve_collapse_paths(conn: sqlite3.Connection, loser: str, survivor: str) -> None:
    """Retain legacy bytes before a reject/repair remaps or drops their row."""
    paths = LocalTrackPaths.for_connection(conn)
    selected = paths.choose(conn, survivor, (loser,))
    legacy = conn.execute("SELECT file_path FROM tracks WHERE stable_id=? AND deleted_at IS NULL", (loser,)).fetchone()
    survivor_exists = conn.execute("SELECT 1 FROM tracks WHERE stable_id=?", (survivor,)).fetchone()
    if legacy is not None and survivor_exists is not None:
        paths.retain_legacy(conn, survivor, legacy[0])
    elif legacy is not None:
        paths.retain_legacy(conn, loser)
    paths.project(conn, survivor, selected)
