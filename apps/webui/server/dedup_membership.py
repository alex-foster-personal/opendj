"""Batched duplicate-cluster membership by stable id (issue #15754)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

_SQL_CHUNK = 500
_DEDUP_TABLES = ("duplicate_clusters", "track_aliases")


@dataclass(frozen=True)
class Membership:
    cluster_id: str | None = None
    count: int = 0  # recordings in the cluster, canonical included


NO_MEMBERSHIP = Membership()


# -----------------------------------------------------------------------------
# helpers


def _chunked(seq: Sequence[str] | Sequence[int], size: int = _SQL_CHUNK) -> Iterator[Sequence]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _placeholders(chunk: Sequence) -> str:
    return ",".join("?" * len(chunk))


def _tables_present(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        f"SELECT name FROM sqlite_master WHERE type='table' AND name IN ({_placeholders(_DEDUP_TABLES)})",
        _DEDUP_TABLES,
    ).fetchall()
    return len(rows) == len(_DEDUP_TABLES)


def _cluster_by_stable_id(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, int]:
    """Map each id that is a canonical or an alias to its lowest cluster id."""
    cluster_by_sid: dict[str, int] = {}
    for chunk in _chunked(ids):
        marks = _placeholders(chunk)
        for query in (
            f"SELECT canonical_stable_id, cluster_id FROM duplicate_clusters WHERE canonical_stable_id IN ({marks})",
            f"SELECT alias_stable_id, cluster_id FROM track_aliases WHERE alias_stable_id IN ({marks})",
        ):
            for raw_sid, raw_cid in conn.execute(query, tuple(chunk)):
                sid, cid = str(raw_sid), int(raw_cid)
                cluster_by_sid[sid] = min(cluster_by_sid.get(sid, cid), cid)
    return cluster_by_sid


def _member_count_by_cluster(conn: sqlite3.Connection, cluster_ids: Sequence[int]) -> dict[int, int]:
    """Count distinct members per cluster: the canonical plus every alias (a self-alias counts once)."""
    members: dict[int, set[str]] = {}
    for chunk in _chunked(cluster_ids):
        marks = _placeholders(chunk)
        for query in (
            f"SELECT cluster_id, canonical_stable_id FROM duplicate_clusters WHERE cluster_id IN ({marks})",
            f"SELECT cluster_id, alias_stable_id FROM track_aliases WHERE cluster_id IN ({marks})",
        ):
            for cid, sid in conn.execute(query, tuple(chunk)):
                members.setdefault(int(cid), set()).add(str(sid))
    return {cid: len(sids) for cid, sids in members.items()}


# -----------------------------------------------------------------------------
# public


def duplicate_membership(conn: sqlite3.Connection, stable_ids: Sequence[str]) -> dict[str, Membership]:
    """Return the duplicate cluster and its recording count for every asked stable id.

    Ids in no cluster, and every id when the dedup tables do not exist yet, map to
    ``NO_MEMBERSHIP``.
    """
    ids = list(dict.fromkeys(stable_ids))
    result = {sid: NO_MEMBERSHIP for sid in ids}
    if not ids or not _tables_present(conn):
        return result
    cluster_by_sid = _cluster_by_stable_id(conn, ids)
    count_by_cluster = _member_count_by_cluster(conn, sorted(set(cluster_by_sid.values())))
    for sid, cid in cluster_by_sid.items():
        result[sid] = Membership(cluster_id=str(cid), count=count_by_cluster[cid])
    return result
