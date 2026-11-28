"""Batched duplicate-cluster membership by stable id (issue #15754).

- [if] duplicate membership is queried [then] each stable id gets its cluster count, [else stop].
- [if] a cluster has canonical C and aliases A1, A2 [then] each maps to that cluster with count 3,
  and an unrelated id maps to no cluster and count 0
- [if] 1,200 ids are asked at once [then] all come back through chunked queries
- [if] the dedup tables do not exist yet [then] every id maps to no membership without raising
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from apps.dedup.clusters_write import record_hash_duplicate
from apps.dedup.schema import ensure_schema
from apps.webui.server.dedup_membership import NO_MEMBERSHIP, Membership, duplicate_membership

pytestmark = [pytest.mark.requirement("LIBMX-16872")]


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = ensure_schema(tmp_path / "dedup.sqlite")
    yield connection
    connection.close()


def _seed_cluster(
    conn: sqlite3.Connection,
    cluster_id: int,
    canonical: str,
    aliases: list[str],
    *,
    self_alias: bool,
) -> None:
    conn.execute(
        "INSERT INTO duplicate_clusters (cluster_id, canonical_stable_id, canonical_path, rationale) "
        "VALUES (?, ?, ?, 'test')",
        (cluster_id, canonical, f"/music/{canonical}.mp3"),
    )
    members = [canonical, *aliases] if self_alias else aliases
    conn.executemany(
        "INSERT INTO track_aliases (alias_stable_id, alias_path, cluster_id, canonical_stable_id, similarity) "
        "VALUES (?, ?, ?, ?, 1.0)",
        [(alias, f"/music/{alias}.mp3", cluster_id, canonical) for alias in members],
    )
    conn.commit()


@pytest.mark.parametrize("self_alias", [True, False])
def test_canonical_and_aliases_share_cluster_with_count_three(conn: sqlite3.Connection, self_alias: bool) -> None:
    _seed_cluster(conn, 7, "C", ["A1", "A2"], self_alias=self_alias)
    result = duplicate_membership(conn, ["C", "A1", "A2", "X"])
    for sid in ("C", "A1", "A2"):
        assert result[sid] == Membership(cluster_id="7", count=3), f"{sid} lost its cluster membership"
    assert result["X"] == Membership(cluster_id=None, count=0), "unrelated id gained a membership"


def test_writer_output_counts_distinct_members(conn: sqlite3.Connection) -> None:
    for alias in ("A1", "A2"):
        assert record_hash_duplicate(conn, alias, "C", "hash", new_path=f"/{alias}", existing_path="/C")
    result = duplicate_membership(conn, ["C", "A1", "A2"])
    cluster_ids = {m.cluster_id for m in result.values()}
    assert len(cluster_ids) == 1 and None not in cluster_ids, "writer members do not share one cluster"
    assert {m.count for m in result.values()} == {3}, "self-alias row was double counted"


def test_1200_ids_chunked(conn: sqlite3.Connection) -> None:
    if hasattr(conn, "setlimit"):
        conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
    for i in range(1200):
        _seed_cluster(conn, i + 1, f"c{i}", [f"a{i}"], self_alias=False)
    asked = [f"c{i}" for i in range(1200)] + [f"a{i}" for i in range(1200)]
    result = duplicate_membership(conn, asked)
    assert len(result) == len(asked), "reader dropped ids"
    assert all(m.count == 2 for m in result.values()), "reader missed members across chunks"
    assert result["c0"].cluster_id == result["a0"].cluster_id == "1"


def test_missing_tables_answer_no_membership() -> None:
    empty = sqlite3.connect(":memory:")
    try:
        assert duplicate_membership(empty, ["a", "b"]) == {"a": NO_MEMBERSHIP, "b": NO_MEMBERSHIP}
    finally:
        empty.close()


def test_empty_and_repeated_input(conn: sqlite3.Connection) -> None:
    assert duplicate_membership(conn, []) == {}
    assert duplicate_membership(conn, ["X", "X"]) == {"X": NO_MEMBERSHIP}


def test_id_in_two_clusters_picks_lowest(conn: sqlite3.Connection) -> None:
    _seed_cluster(conn, 9, "C9", ["S"], self_alias=False)
    _seed_cluster(conn, 4, "C4", ["S", "B"], self_alias=False)
    assert duplicate_membership(conn, ["S"])["S"] == Membership(cluster_id="4", count=3)
