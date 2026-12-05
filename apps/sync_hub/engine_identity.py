"""CLOUDSYNC-07: collapse the same audio under two ``tracks`` primary keys.

Path-tier (``inferred``) ``stable_id`` is minted from a local path and mtime,
so it is never a merge key. Merge identity is ``content_hash`` or
tag-independent ``audio_hash`` first, then a
normalizable ISRC, then a fingerprint-tier ``stable_id`` (already a global
PK, so ordinary LWW covers it). Hashless rows may also match one compatible
group by complete normalized title/artists and duration within 1000 ms.

When an incoming ``tracks`` row shares a content identity with a stored row
under a different PK, the merge keeps one survivor (deterministic LWW, with
the smaller PK as the tie-break so both peers converge), remaps every child
that REFERENCES ``tracks(stable_id)`` onto that survivor, and drops the
loser. Conflicting identity signals quarantine the incoming row rather than
silently duplicating or silently collapsing.

Do not add ``tracks`` to :data:`apps.sync_hub.protocol_common.NATURAL_KEYS`.
That path hard-deletes UNIQUE-index collisions; children of ``tracks`` would
CASCADE or orphan. This module is the dedicated collapse-then-remap path.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from apps.shared.state.ids import normalise_isrc
from apps.shared.state.sync_stamp import LOCAL_CHANGELOG_TABLE
from apps.shared.text import as_text
from apps.sync_hub import conflict_trash, protocol
from apps.sync_hub.engine_common import (
    CHANGELOG_TABLES,
    HUB_CHANGELOG_TABLE,
    SyncApplyError,
)
from apps.sync_hub.engine_identity_queries import (
    StoredMatch,
    matches_by_hash,
    matches_by_isrc,
)
from apps.sync_hub.protocol import MEMBERSHIP_SPEC, MEMBERSHIP_TABLE, SPEC_BY_TABLE, RowChange
from apps.sync_hub.sync_set import PARENT_KEYS
from apps.sync_hub.track_metadata_identity import MetadataCandidateIndex

log = logging.getLogger("apps.sync_hub.engine")

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

Kind = Literal["none", "conflict", "quarantined", "incoming_wins", "incoming_loses"]


class SyncIdentityPreflightError(RuntimeError):
    """First-sync refused: inferred-tier rows still lack content identity."""


@dataclass(frozen=True)
class IdentityDecision:
    """What content identity says about one incoming ``tracks`` row.

    ``kind == "none"`` means there is no different-PK stored row sharing a
    merge key, so ordinary PK LWW proceeds. ``stored_pks`` are the different
    PKs that matched; ``survivor_pk`` is set when the incoming row loses.
    """

    kind: Kind
    stored_pks: tuple[str, ...] = ()
    survivor_pk: str | None = None
    faults: tuple[protocol.StampFault, ...] = ()


def _ident(name: str) -> str:
    """Allowlist a SQL identifier before interpolating it into a PRAGMA."""
    if not _IDENT.match(name):
        raise SyncApplyError(f"refusing to interpolate {name!r} as a SQL identifier")
    return name


def _incoming_beats(change: RowChange, stored_key: tuple[str, str], stored_pk: str) -> bool:
    """Same LWW rule as natural-key duplicates: sort key, then smaller PK."""
    if change.sort_key != stored_key:
        return change.sort_key > stored_key
    return change.pk < (stored_pk,)


def _signals_conflict(incoming: Mapping[str, Any], stored: StoredMatch) -> bool:
    """True when two rows share one identity key but disagree on another.

    Same ``content_hash`` or ``audio_hash`` with two normalizable ISRCs, or the same
    normalizable ISRC with two ``content_hash`` values. Either is a silent
    dup or a silent collapse if we guessed.
    """
    incoming_hash = as_text(incoming.get("content_hash"))
    stored_hash = as_text(stored.content_hash)
    incoming_audio_hash = as_text(incoming.get("audio_hash"))
    stored_audio_hash = as_text(stored.audio_hash)
    incoming_isrc = normalise_isrc(as_text(incoming.get("isrc")))
    stored_isrc = normalise_isrc(as_text(stored.isrc))
    if (incoming_hash and stored_hash and incoming_hash == stored_hash) or (
        incoming_audio_hash and stored_audio_hash and incoming_audio_hash == stored_audio_hash
    ):
        return bool(incoming_isrc and stored_isrc and incoming_isrc != stored_isrc)
    if incoming_isrc and stored_isrc and incoming_isrc == stored_isrc:
        return bool(incoming_hash and stored_hash and incoming_hash != stored_hash)
    return False


def _find_matches(
    conn: sqlite3.Connection, change: RowChange, metadata_index: MetadataCandidateIndex | None
) -> tuple[list[StoredMatch], bool]:
    incoming_pk = change.pk[0]
    content_hash = as_text(change.values.get("content_hash"))
    audio_hash = as_text(change.values.get("audio_hash"))
    if content_hash or audio_hash:
        matches = matches_by_hash(conn, incoming_pk, content_hash, audio_hash)
        if matches:
            return matches, False
    isrc = normalise_isrc(as_text(change.values.get("isrc")))
    if isrc:
        matches = matches_by_isrc(conn, incoming_pk, isrc, as_text(change.values.get("isrc")))
        if matches:
            return matches, False
    if not content_hash and not audio_hash:
        index = metadata_index if metadata_index is not None else MetadataCandidateIndex(conn)
        return index.matches(change.values, incoming_pk), True
    return [], False


def _metadata_conflict(incoming: Mapping[str, Any], matches: Sequence[StoredMatch]) -> bool:
    """Metadata may identify one strong group, never choose among recordings."""
    isrcs = {normalise_isrc(as_text(incoming.get("isrc")))}
    isrcs.update(normalise_isrc(match.isrc) for match in matches)
    if len(isrcs - {None}) > 1:
        return True
    return len(matches) > 1 and not _one_metadata_candidate_group(matches)


def _one_metadata_candidate_group(matches: Sequence[StoredMatch]) -> bool:
    """Multiple candidates need a shared hash family or uncontradicted ISRC."""
    # Multiple rows must have one shared stronger key. Hashless metadata twins
    # are distinct possible survivors until the hub has persisted a verdict.
    content_hashes = {match.content_hash for match in matches}
    audio_hashes = {match.audio_hash for match in matches}
    if (len(content_hashes) == 1 and None not in content_hashes) or (
        len(audio_hashes) == 1 and None not in audio_hashes
    ):
        return True
    common_isrc = {normalise_isrc(match.isrc) for match in matches}
    return (
        len(common_isrc) == 1 and None not in common_isrc
        and len(content_hashes - {None}) <= 1 and len(audio_hashes - {None}) <= 1
    )


def is_removed(values: Mapping[str, Any]) -> bool:
    """True when a ``tracks`` row is a tombstone, so it takes no part in a collapse.

    CLOUDSYNC-31: the stored side of a match already skips tombstones
    (``matches_by_hash`` and ``matches_by_isrc`` filter ``deleted_at IS
    NULL``); this is the incoming side of the same rule. A removed row and a
    live row with the same audio are a removal and a deliberate re-add, not
    two copies of one track: collapsing them either erased the tombstone
    (the removed row lost, was hard-deleted on its sender, and a rescan
    re-inserted it live) or erased the re-add (the tombstone won and the
    live row was dropped). The removed row is decided by its own primary
    key's lifecycle instead (:mod:`apps.sync_hub.track_lifecycle`).
    """
    return values.get(protocol.DELETED_AT) is not None


def resolve_track_identity(
    conn: sqlite3.Connection, change: RowChange, *, metadata_index: MetadataCandidateIndex | None = None
) -> IdentityDecision:
    """Decide content identity for an incoming ``tracks`` row.

    Fingerprint-tier PKs are already global; this function only fires for a
    different stored PK sharing ``content_hash`` or a normalizable ISRC.
    Path-tier ``stable_id`` is ignored on purpose. Hashless rows, including
    ``hash_pending``, may match one unambiguous complete metadata identity.
    """
    if change.table != "tracks":
        return IdentityDecision(kind="none")
    if is_removed(change.values):
        return IdentityDecision(kind="none")
    matches, metadata = _find_matches(conn, change, metadata_index)
    if not matches:
        return IdentityDecision(kind="none")
    stored_pks = tuple(match.pk for match in matches)
    faults = tuple(fault for match in matches for fault in match.faults)
    if faults:
        return IdentityDecision(kind="quarantined", stored_pks=stored_pks, faults=faults)
    if (metadata and _metadata_conflict(change.values, matches)) or any(
        _signals_conflict(change.values, match) for match in matches
    ):
        return IdentityDecision(kind="conflict", stored_pks=stored_pks)
    if all(_incoming_beats(change, match.sort_key, match.pk) for match in matches):
        return IdentityDecision(kind="incoming_wins", stored_pks=stored_pks)
    champion = max(
        matches,
        key=lambda match: (match.sort_key, _invert_pk(match.pk)),
    )
    return IdentityDecision(
        kind="incoming_loses",
        stored_pks=stored_pks,
        survivor_pk=champion.pk,
    )


def _invert_pk(pk: str) -> str:
    """Sort key so ``max`` prefers the smaller PK on a stamp tie.

    LWW on equality keeps the smaller PK (both peers must converge on the
    same survivor). ``max`` over ``(sort_key, invert)`` does that without
    a custom comparator.
    """
    return "".join(chr(255 - ord(ch)) for ch in pk)


def _follow_remap(remap: Mapping[str, str], pk: str) -> str:
    """Walk ``pk -> survivor`` until it stops, so a chain of collapses lands."""
    seen: set[str] = set()
    current = pk
    while current in remap and current not in seen:
        seen.add(current)
        current = remap[current]
    return current


def _rewrite_incoming_stable_id(
    change: RowChange,
    values: dict[str, Any],
    pk: list[str],
    remap: Mapping[str, str],
) -> bool:
    old = as_text(values.get("stable_id"))
    if old is None or old not in remap:
        return False
    survivor = _follow_remap(remap, old)
    values["stable_id"] = survivor
    spec = SPEC_BY_TABLE.get(change.table)
    if spec is not None:
        for index, column in enumerate(spec.pk):
            if column == "stable_id":
                pk[index] = survivor
    return True


def _rewrite_incoming_parent_tracks(
    change: RowChange,
    values: dict[str, Any],
    remap: Mapping[str, str],
) -> bool:
    rewritten = False
    for parent, column in PARENT_KEYS.get(change.table, ()):
        if parent != "tracks":
            continue
        old_parent = as_text(values.get(column))
        if old_parent is not None and old_parent in remap:
            values[column] = _follow_remap(remap, old_parent)
            rewritten = True
    return rewritten


def _rewrite_incoming_members(
    members: tuple[dict[str, Any], ...] | None,
    remap: Mapping[str, str],
) -> tuple[tuple[dict[str, Any], ...] | None, bool]:
    if members is None:
        return None, False
    new_members: list[dict[str, Any]] = []
    rewritten = False
    for member in members:
        item = dict(member)
        member_id = as_text(item.get("stable_id"))
        if member_id is not None and member_id in remap:
            item["stable_id"] = _follow_remap(remap, member_id)
            rewritten = True
        new_members.append(item)
    return tuple(new_members), rewritten


def rewrite_incoming_change(change: RowChange, remap: Mapping[str, str]) -> RowChange:
    """Rewrite loser PKs in a later row of the same batch onto the survivor.

    Incoming children of a losing ``tracks`` row still name the loser's
    ``stable_id``. Applying them as-is is a FOREIGN KEY 409. Rewriting them
    onto the survivor is what lets both machines' locations land. The map
    may include remaps persisted from earlier HTTP batches.
    """
    if not remap:
        return change
    values = dict(change.values)
    pk = list(change.pk)
    rewritten = _rewrite_incoming_stable_id(change, values, pk, remap)
    rewritten = _rewrite_incoming_parent_tracks(change, values, remap) or rewritten
    members, members_rewritten = _rewrite_incoming_members(change.members, remap)
    rewritten = members_rewritten or rewritten
    if not rewritten:
        return change
    return RowChange(
        table=change.table,
        pk=tuple(pk),
        values=values,
        members=members,
    )


def names_held_parent(change: RowChange, held: set[str]) -> bool:
    """True when this row (or its membership bundle) names a held track PK."""
    if not held:
        return False
    sid = as_text(change.values.get("stable_id"))
    if sid is not None and sid in held:
        return True
    for parent, column in PARENT_KEYS.get(change.table, ()):
        if parent != "tracks":
            continue
        ref = as_text(change.values.get(column))
        if ref is not None and ref in held:
            return True
    if change.members:
        return any((as_text(member.get("stable_id")) or "") in held for member in change.members)
    return False


def _child_tables(conn: sqlite3.Connection) -> tuple[tuple[str, tuple[str, ...], str], ...]:
    """Tables with an FK column referencing ``tracks``, and that column's name."""
    found: list[tuple[str, tuple[str, ...], str]] = []
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY 1"):
        table = str(name)
        if not _IDENT.match(table) or table == "tracks":
            continue
        fks = conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
        for fk in fks:
            if fk[2] != "tracks":
                continue
            to_column = fk[4]
            if to_column not in (None, "stable_id"):
                continue
            column = str(fk[3])
            pk = tuple(str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})") if row[5])
            found.append((table, pk, column))
            break
    return tuple(found)


def _table_columns(conn: sqlite3.Connection, table: str) -> tuple[str, ...]:
    return tuple(str(row[1]) for row in conn.execute(f"PRAGMA table_info({_ident(table)})"))


def _rekey_child_changelog(
    conn: sqlite3.Connection,
    table: str,
    moves: Sequence[tuple[Sequence[Any], Sequence[Any] | None]],
) -> None:
    """Carry each moved row's changelog entries to its new key, or drop them.

    ``moves`` pairs a loser row's old key with the key it was written under
    on the survivor, or ``None`` where the survivor already held that key and
    the loser's row was discarded. A moved row keeps its entries, seq
    included, so a write still above the push fence is offered under the key
    it now lives at; dropping them left a row the offer never selects and the
    digest still counts (CLOUDSYNC-32: an edit on a settled loser raised the
    ADR 04 c6 alarm on every sync).
    """
    if table not in SPEC_BY_TABLE and table != MEMBERSHIP_TABLE:
        return
    changelogs = [name for name in (HUB_CHANGELOG_TABLE, LOCAL_CHANGELOG_TABLE) if name in CHANGELOG_TABLES]
    for old_pk, new_pk in moves:
        row_pk = protocol.encode_row_pk(tuple(str(part) for part in old_pk))
        for changelog in changelogs:
            _rekey_one(conn, changelog, table, row_pk, new_pk)


def _rekey_one(conn: sqlite3.Connection, changelog: str, table: str, row_pk: str, new_pk: Sequence[Any] | None) -> None:
    if new_pk is None:
        conn.execute(f"DELETE FROM {changelog} WHERE table_name = ? AND row_pk = ?", (table, row_pk))
        return
    conn.execute(
        f"UPDATE {changelog} SET row_pk = ? WHERE table_name = ? AND row_pk = ?",
        (protocol.encode_row_pk(tuple(str(part) for part in new_pk)), table, row_pk),
    )


def _key_held(conn: sqlite3.Connection, table: str, pk: Sequence[str], key: Sequence[Any]) -> bool:
    where_pk = " AND ".join(f"{_ident(column)} IS ?" for column in pk)
    return conn.execute(f"SELECT 1 FROM {_ident(table)} WHERE {where_pk}", tuple(key)).fetchone() is not None


def _survivor_keys(
    conn: sqlite3.Connection, table: str, pk: Sequence[str], column: str, loser: str, survivor: str
) -> list[tuple[tuple[Any, ...], tuple[Any, ...]]]:
    """Each loser row's key paired with the same key under ``survivor``."""
    rows = conn.execute(
        f"SELECT {', '.join(_ident(name) for name in pk)} FROM {_ident(table)} WHERE {_ident(column)} = ?",
        (loser,),
    ).fetchall()
    return [
        (tuple(old), tuple(survivor if name == column else value for name, value in zip(pk, old, strict=True)))
        for old in rows
    ]


def _remap_pk_includes_track(
    conn: sqlite3.Connection,
    table: str,
    columns: Sequence[str],
    pk: Sequence[str],
    column: str,
    loser: str,
    survivor: str,
) -> None:
    """Copy the loser's rows onto the survivor's key, keep the survivor's on a clash.

    A key the survivor already held is decided before the copy, and a key
    the copy did not write (another UNIQUE index refused it) is checked
    after, so only a row that really moved keeps its changelog entries.
    """
    planned = _survivor_keys(conn, table, pk, column, loser, survivor)
    free = [(old, new) for old, new in planned if not _key_held(conn, table, pk, new)]
    select_list = ", ".join("?" if name == column else _ident(name) for name in columns)
    conn.execute(
        f"INSERT OR IGNORE INTO {_ident(table)} "
        f"({', '.join(_ident(name) for name in columns)}) "
        f"SELECT {select_list} FROM {_ident(table)} WHERE {_ident(column)} = ?",
        (survivor, loser),
    )
    moved = {old: new for old, new in free if _key_held(conn, table, pk, new)}
    conn.execute(f"DELETE FROM {_ident(table)} WHERE {_ident(column)} = ?", (loser,))
    _rekey_child_changelog(conn, table, [(old, moved.get(old)) for old, _new in planned])


def _remap_locations(conn: sqlite3.Connection, loser: str, survivor: str) -> None:
    rows = conn.execute(
        """
        SELECT location_id, machine_id, kind, file_path, remote_url
        FROM track_locations WHERE stable_id = ?
        """,
        (loser,),
    ).fetchall()
    for location_id, machine_id, kind, file_path, remote_url in rows:
        conflict = conn.execute(
            """
            SELECT location_id FROM track_locations
            WHERE stable_id = ?
              AND (machine_id IS ? OR (machine_id IS NULL AND ? IS NULL))
              AND kind = ?
              AND (
                    (file_path IS NOT NULL AND file_path = ?)
                 OR (remote_url IS NOT NULL AND remote_url = ?)
              )
              AND location_id != ?
            """,
            (
                survivor,
                machine_id,
                machine_id,
                kind,
                file_path,
                remote_url,
                location_id,
            ),
        ).fetchone()
        if conflict is not None:
            conflict_trash.capture_stored_loser(
                conn,
                "track_locations",
                (str(location_id),),
                conflict_trash.REASON_IDENTITY_COLLAPSE,
            )
            conn.execute(
                "DELETE FROM track_locations WHERE location_id = ?",
                (location_id,),
            )
            # Same vacuum as _drop_superseded: the UNIQUE index cannot hold
            # both twins, and a leftover changelog entry is Sentry OPEN-DJ-BE-7H
            # (spoke_push skips it with ADR 04 c4's hard-delete ERROR).
            _rekey_child_changelog(conn, "track_locations", [((location_id,), None)])
            continue
        conn.execute(
            "UPDATE track_locations SET stable_id = ? WHERE location_id = ?",
            (survivor, location_id),
        )


def _remap_memberships(conn: sqlite3.Connection, loser: str, survivor: str) -> None:
    playlist_ids = [
        str(row[0])
        for row in conn.execute(
            "SELECT DISTINCT playlist_id FROM playlist_memberships WHERE stable_id = ?",
            (loser,),
        )
    ]
    for playlist_id in playlist_ids:
        already = conn.execute(
            "SELECT 1 FROM playlist_memberships WHERE playlist_id = ? AND stable_id = ? AND edit_id IS NULL LIMIT 1",
            (playlist_id, survivor),
        ).fetchone()
        if already is not None:
            discarded = [
                (str(row[0]), str(row[1]))
                for row in conn.execute(
                    "SELECT playlist_id, position FROM playlist_memberships "
                    "WHERE playlist_id = ? AND stable_id = ? AND edit_id IS NULL",
                    (playlist_id, loser),
                )
            ]
            member_spec = MEMBERSHIP_SPEC
            member_columns = _table_columns(conn, MEMBERSHIP_TABLE)
            for row in conn.execute(
                f"SELECT {', '.join(_ident(column) for column in member_columns)} "
                f"FROM playlist_memberships "
                "WHERE playlist_id = ? AND stable_id = ? AND edit_id IS NULL",
                (playlist_id, loser),
            ):
                values = {column: row[index] for index, column in enumerate(member_columns)}
                pk = tuple(
                    "" if values[column] is None else str(values[column])
                    for column in member_spec.pk
                )
                conflict_trash.capture_stored_loser(
                    conn, MEMBERSHIP_TABLE, pk, conflict_trash.REASON_IDENTITY_COLLAPSE
                )
            conn.execute(
                "DELETE FROM playlist_memberships WHERE playlist_id = ? AND stable_id = ? AND edit_id IS NULL",
                (playlist_id, loser),
            )
            _rekey_child_changelog(conn, MEMBERSHIP_TABLE, [(pk, None) for pk in discarded])
        conn.execute(
            "UPDATE playlist_memberships SET stable_id = ? WHERE playlist_id = ? AND stable_id = ?",
            (survivor, playlist_id, loser),
        )


def _remap_child_column(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    loser: str,
    survivor: str,
) -> None:
    conn.execute(
        f"UPDATE {_ident(table)} SET {_ident(column)} = ? WHERE {_ident(column)} = ?",
        (survivor, loser),
    )


def _remap_update(conn: sqlite3.Connection, table: str, loser: str, survivor: str) -> None:
    conn.execute("SAVEPOINT remap_sid")
    try:
        conn.execute(
            f"UPDATE {_ident(table)} SET stable_id = ? WHERE stable_id = ?",
            (survivor, loser),
        )
    except sqlite3.IntegrityError:
        conn.execute("ROLLBACK TO remap_sid")
        conn.execute(f"DELETE FROM {_ident(table)} WHERE stable_id = ?", (loser,))
    conn.execute("RELEASE remap_sid")


#: Bound on SQL parameters per ``IN (...)`` probe in :func:`losers_with_children`.
_CHILD_PROBE_CHUNK: int = 500


def losers_with_children(conn: sqlite3.Connection, losers: Iterable[str]) -> set[str]:
    """The ``losers`` that still own a row in some ``tracks(stable_id)`` child table.

    :func:`remap_track_children` only reads and writes rows WHERE the discovered
    FK column equals ``loser`` in exactly these tables, so for every other loser
    it is a no-op. A read, safe outside any transaction.
    """
    wanted = list(dict.fromkeys(losers))
    found: set[str] = set()
    for table, _pk, column in _child_tables(conn):
        for start in range(0, len(wanted), _CHILD_PROBE_CHUNK):
            chunk = wanted[start : start + _CHILD_PROBE_CHUNK]
            placeholders = ", ".join("?" for _ in chunk)
            found.update(
                str(row[0])
                for row in conn.execute(
                    f"SELECT DISTINCT {_ident(column)} FROM {_ident(table)} WHERE {_ident(column)} IN ({placeholders})",
                    chunk,
                )
            )
    return found


def remap_track_children(conn: sqlite3.Connection, loser: str, survivor: str) -> None:
    """Point every ``tracks(stable_id)`` child at ``survivor``, then the loser
    row can be dropped without CASCADE-deleting those children."""
    if loser == survivor:
        return
    for table, pk, column in _child_tables(conn):
        if table == "track_locations":
            _remap_locations(conn, loser, survivor)
            continue
        if table == MEMBERSHIP_TABLE:
            _remap_memberships(conn, loser, survivor)
            continue
        columns = _table_columns(conn, table)
        if column in pk:
            # Any key column, not only ``stable_id``: ``track_user_value`` is keyed by
            # ``track_id``, and a plain UPDATE hits its PRIMARY KEY when both tracks
            # hold a value for one field (issue #7880).
            _remap_pk_includes_track(conn, table, columns, pk, column, loser, survivor)
            continue
        if column != "stable_id":
            _remap_child_column(conn, table, column, loser, survivor)
            continue
        _remap_update(conn, table, loser, survivor)


def unsyncable_inferred_pks(conn: sqlite3.Connection) -> tuple[str, ...]:
    """Live inferred-tier ``tracks`` rows with no ``content_hash`` and no ISRC."""
    rows = conn.execute(
        """
        SELECT stable_id, isrc FROM tracks
        WHERE deleted_at IS NULL
          AND stable_id_tier = 'inferred'
          AND (content_hash IS NULL OR content_hash = '')
          AND (audio_hash IS NULL OR audio_hash = '')
        """
    ).fetchall()
    return tuple(str(pk) for pk, isrc in rows if normalise_isrc(as_text(isrc)) is None)


def hub_library_size(conn: sqlite3.Connection) -> int:
    """How many live ``tracks`` rows this database holds.

    A COUNT, deliberately, and not the set of ``origin_device_id`` values that
    authored them. Attribution looked like the better signal and is not: a
    library migrated from an older schema carries ``origin_device_id IS NULL``
    on every row, so the authoring machine is simply not recorded. Measured on
    the author's own 9194-track library after its first seed, Sat 12 Sep 2026 --
    every hub row came back unattributed. An origin-based check would then read
    its OWN seeded rows as a foreign library and refuse that machine's second
    sync. A count cannot be wrong that way: it answers the only question
    a caller asks of it, which is whether a library is already here.
    """
    return int(conn.execute("SELECT COUNT(*) FROM tracks WHERE deleted_at IS NULL").fetchone()[0])


def log_hash_conflict(
    stable_id: str,
    incoming_hash: str,
    stored_hash: str,
    incoming_stamp: tuple[str, str],
    stored_stamp: tuple[str, str],
) -> None:
    """Log when two pushes disagree on ``content_hash`` for one ``stable_id``."""
    log.warning(
        "tracks %s: conflicting content_hash values incoming=%r stored=%r; "
        "incoming stamp=%s origin=%s stored stamp=%s origin=%s; "
        "last-writer-wins keeps one row",
        stable_id,
        incoming_hash,
        stored_hash,
        incoming_stamp[0],
        incoming_stamp[1],
        stored_stamp[0],
        stored_stamp[1],
    )


def assert_identity_ready(conn: sqlite3.Connection) -> None:
    """Refuse to start a sync while inferred-tier rows still lack identity.

    Superseded for hash_pending rows (ADR-0068): they travel to the hub and
    backfill later. This guard now applies only when a caller explicitly
    opts out of hash_pending (legacy tests and preflight helpers).
    """
    unsyncable = unsyncable_inferred_pks(conn)
    if not unsyncable:
        return
    raise SyncIdentityPreflightError(
        f"{len(unsyncable)} live inferred-tier tracks row(s) have no "
        f"content_hash and no normalizable ISRC; merging them into a library "
        f"another machine already seeded would duplicate overlapping "
        f"recordings. Rows whose audio is still on this machine: backfill "
        f"with `python -m apps.shared.state.backfill_content_hash --live`. "
        f"Rows whose audio is missing CANNOT be hashed and the backfill will "
        f"not move them -- relink those first (`/fix-links`), because a hash "
        f"needs a file to read."
    )


__all__ = [
    "IdentityDecision",
    "SyncIdentityPreflightError",
    "_follow_remap",
    "assert_identity_ready",
    "hub_library_size",
    "is_removed",
    "log_hash_conflict",
    "losers_with_children",
    "names_held_parent",
    "remap_track_children",
    "resolve_track_identity",
    "rewrite_incoming_change",
    "unsyncable_inferred_pks",
]
