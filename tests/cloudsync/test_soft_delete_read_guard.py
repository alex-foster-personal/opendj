"""Round 4 finding R5: the structural guard that every synced-table read
filters ``deleted_at`` or carries a reviewed exemption.

Split out of ``test_soft_delete_readers.py`` (round 4 quality-gate ratchet:
that file crossed 600 lines once the R5 guard was added alongside the round
3/4 behavioral readers). Same contract
(``private-path-redacted`` point 5); ``_apps_py_files`` is imported
from ``test_soft_delete`` rather than duplicated, since both structural
guards (this one and the hard-DELETE guard) walk the same tree.

private-path-redacted finding R5 and Part 3 item 4: the
round 3 fixes closed five named readers (see
``test_soft_delete_readers.py``); the round 2 review found the tail by
grepping "FROM tracks with no deleted_at anywhere". This module makes that a
permanent, structural check across ALL eight synced tables -- the read-side
twin of ``test_no_hard_delete_on_a_synced_table_outside_the_allowlist``
(``test_soft_delete.py``).

Acceptance criterion: if any file under ``apps/`` reads a synced table
without filtering ``deleted_at`` and carries no reviewed exemption, or an
exemption no longer matches real source, finding R5 is unfixed somewhere
this suite has not looked yet -- broken.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .test_soft_delete import _apps_py_files

# ----- round 4 (R5): every SELECT of a synced table is deleted_at-honest ----
#
# private-path-redacted finding R5 and Part 3 item 4. The
# round 3 fixes closed five named readers; the round 2 review found the tail by
# grepping "FROM tracks with no deleted_at anywhere". This guard makes that a
# permanent, structural check across ALL eight synced tables: a file that reads
# a synced table must filter deleted_at on a read of that table, OR carry a
# reviewed exemption below. It is the read-side twin of
# test_no_hard_delete_on_a_synced_table_outside_the_allowlist
# (test_soft_delete.py).


def _sql_text(node: ast.AST) -> str | None:
    """The literal SQL a string node carries, or None if it is not one.

    Adjacent string literals Python already merged into one ``Constant``.
    An f-string (``JoinedStr``) has its literal parts kept and every
    ``{placeholder}`` replaced by a marker that cannot read as a table name --
    so a dynamic ``FROM {spec.name}`` is invisible to the FROM regex, which is
    correct: the sync engine reads synced tables dynamically and MUST see
    tombstones. String ``+`` concatenation of two literals is folded too.
    """
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            else:
                parts.append(" {} ")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _sql_text(node.left), _sql_text(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _iter_sql_strings(tree: ast.AST) -> list[str]:
    """Every top-level SQL string in ``tree`` (nested parts not double-counted)."""
    out: list[str] = []

    def visit(node: ast.AST) -> None:
        text = _sql_text(node)
        if text is not None:
            out.append(text)
            return  # a string node: do not descend into its own parts
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return out


_FROM_RE = re.compile(r'\bFROM\s+"?(\w+)"?')

# The subset of _SYNCED_TABLES whose ROWS are the user-visible or sync-visible
# ENTITIES a listing can resurface once tombstoned: a track, a playlist, a
# playlist membership. These are the tables a soft-delete is actually stamped
# onto today (playlists + memberships via StateWriter.delete_playlist; tracks
# via the future track-delete path that round 3 already fixed readers against
# defensively). The other synced tables (track_vendor_ids, track_fields,
# track_locations, sync_policies, playlist_pins) carry a deleted_at column --
# v6 added it uniformly -- but nothing stamps it INDEPENDENTLY of a parent
# entity, and every read of them is a per-entity join scoped by an
# already-filtered parent, so a listing-resurfacing bug is not reachable
# through them. When one of those tables gains its own tombstoning, add it
# here and re-triage its readers.
#
# ``lyric_verdict`` (schema v10) is the first table to arrive already
# qualifying: the licensing purge stamps ITS deleted_at directly, with no
# parent tombstone involved, so an unfiltered triage listing would resurface
# lyrics this repo has promised a provider it dropped. Its readers must also
# filter the PARENT ``tracks`` tombstone, because the FK's ON DELETE CASCADE
# never fires -- hard DELETE of a track is forbidden repo-wide -- so a
# tombstoned track would otherwise keep a live-looking verdict.
#
# ``feedback_pins`` (schema v12) qualifies the same way: archiving a pin
# stamps its own deleted_at, so a reader that lists live pins must filter it.
_ENTITY_TABLES: frozenset[str] = frozenset({
    "tracks", "playlists", "playlist_memberships", "lyric_verdict",
    "feedback_pins",
})


def _synced_reads(sql_strings: list[str]) -> tuple[set[str], set[str]]:
    """(entity tables read, entity tables read WITH a deleted_at filter).

    A "read" is a SELECT that names an entity table after FROM. ``deleted_at``
    anywhere in the same statement string counts as filtering every entity
    table that statement reads -- coarse per-statement, but rolled up
    per-(file, table): a file passes for table T when SOME read of T filters
    deleted_at, so a legitimate PK-exact lookup (``WHERE stable_id = ?``)
    alongside a filtered listing does not each need its own exemption. It is
    an UNFILTERED listing with no filtered sibling read that trips this.
    """
    read: set[str] = set()
    filtered: set[str] = set()
    for sql in sql_strings:
        if "SELECT" not in sql.upper():
            continue
        tables = {t for t in _FROM_RE.findall(sql) if t in _ENTITY_TABLES}
        if not tables:
            continue
        read |= tables
        if "deleted_at" in sql:
            filtered |= tables
    return read, filtered


# (relative file, entity table) reads left unfiltered on purpose. Every entry
# is a read that does NOT (and need not) filter deleted_at, with the reason.
# This is the read-side counterpart to _ALLOWED_HARD_DELETES; keep it narrow
# and keep the reasons honest. Writers (StateWriter, the Spotify importer, the
# rekordbox ingest) are NOT here: their entity reads already carry
# ``deleted_at`` -- they read it to reactivate a tombstone -- so they pass the
# guard on their own rather than needing an exemption.
_ALLOWED_UNFILTERED_READS: frozenset[tuple[str, str]] = frozenset({
    # PK-exact lookups for an already-resolved id, not listings. A caller that
    # already holds a stable_id got it from a filtered listing; re-filtering
    # here would only turn a tombstoned-but-referenced row into a confusing
    # "not found" instead of a clear tombstone.
    #   hydration_core._content_hash: SELECT content_hash FROM tracks WHERE
    #   stable_id = ? (its listing reads DO filter deleted_at; only this PK
    #   lookup does not). Round 4 split the read path out of hydration.py
    #   into hydration_core.py (quality-gate file_size ratchet); the read
    #   moved with it.
    ("apps/cloud/hydration_core.py", "tracks"),
    #   engine_changes (the sync layer itself): SELECT ... FROM tracks WHERE
    #   stable_id = ?, FROM playlist_memberships WHERE stable_id = ?, FROM
    #   playlists WHERE playlist_id = ? -- PK-exact reads that build the
    #   outbound change rows for an already-resolved pk, and a tombstoned
    #   row MUST be read here so its deletion replicates to the peer (round
    #   2 CI green, Wed 16 Sep 2026).
    ("apps/sync_hub/engine_changes.py", "tracks"),
    ("apps/sync_hub/engine_changes.py", "playlist_memberships"),
    ("apps/sync_hub/engine_changes.py", "playlists"),
    #   stale_copy.classify (CLOUDSYNC-30, issue #4628): SELECT stable_id FROM
    #   tracks WHERE stable_id IN (...) asks whether the hub holds a row at
    #   all. A stored TOMBSTONE must count as held: the lifecycle rule then
    #   keeps the track removed, and filtering it out would refuse a push the
    #   tombstone already answers.
    ("apps/sync_hub/stale_copy.py", "tracks"),
    #   next_playlist_revision: SELECT updated_at FROM playlists WHERE
    #   playlist_id = ? -- reads a row insert_playlist/set_playlist_memberships/
    #   delete_playlist already resolved (live or tombstoned) to compute a
    #   revision distinct from its stored updated_at; those callers' OWN
    #   playlists reads filter deleted_at (writer_playlists.py) where it
    #   matters for reactivation. Was a passing sibling read in the same file
    #   before round 4 first split the playlist writes out into
    #   writer_playlists.py, then split again into writer_common.py alongside
    #   immediate_transaction (both quality-gate file_size ratchet passes);
    #   this PK-exact lookup needs its own entry now that it is the only
    #   "playlists" read left outside writer_playlists.py.
    ("apps/shared/state/writer_common.py", "playlists"),
    #   provenance: SELECT ... FROM tracks WHERE stable_id = ? for a join key
    #   (round 3 R5 judged this one safe explicitly).
    ("apps/shared/state/provenance.py", "tracks"),
    #   engine_playlist_completion (the sync layer): SELECT <all columns> FROM
    #   playlists WHERE playlist_id = ? -- a PK-exact sync-apply read that
    #   compares the stored parent column by column, deleted_at included, so it
    #   MUST see a tombstoned row.
    ("apps/sync_hub/engine_playlist_completion.py", "playlists"),

    # Migration / DDL SQL. The v4->v6 rebuild and its INSERT ... SELECT copies
    # predate deleted_at semantics and MUST carry every row across the rebuild;
    # filtering would drop tombstones the fleet still needs to converge on.
    # apps/shared/state/schema.py no longer needs its own entry here: PR #383
    # added deleted_at-filtered reads of tracks (the tracks_available /
    # tracks_unavailable / track_fields_available views), which -- per the
    # per-(file, table) rollup this guard uses -- now gives the file a
    # filtered sibling read for "tracks", so the still-unfiltered v4->v6
    # migration copy passes without its own exemption.
    ("apps/engine_core/store/schema.py", "tracks"),
    #   apps/shared/state/migrations.py: the same v4->v5 track_locations
    #   backfill INSERT ... SELECT FROM tracks (predates deleted_at, same
    #   rationale as the engine_core copy above). Issue #1583 split the
    #   migration ladder out of schema.py into two sibling modules
    #   (migrations.py for v1-v5, migrations_v6_v8.py for v6-v8) because the
    #   ladder alone had grown past the file-size gate; the filtered
    #   tracks_available/tracks_unavailable views that used to give this SQL
    #   a same-file filtered sibling now live in migrations_v6_v8.py instead,
    #   so this file needs its own explicit entry, same as
    #   hydration_core.py and writer_common.py above did after their splits.
    ("apps/shared/state/migrations.py", "tracks"),

    # The launcher DB is a DERIVED copy, not state.db. bootstrap_db.py projects
    # state.db INTO the launcher's own sqlite file and already applies
    # WHERE deleted_at IS NULL at that boundary (bootstrap_db.py ~line 283, a
    # dynamic where_sql the AST cannot see as a literal). db_schema.py holds the
    # shared BACKFILL ... SELECT FROM tracks DDL (no deleted_at on the derived
    # launcher-bootstrap copy; bench fixtures are throwaway). One hop removed
    # from the synced table.
    ("apps/launcher/scripts/bootstrap_db.py", "tracks"),
    ("apps/launcher/scripts/db_schema.py", "tracks"),

    # play_orders reads memberships for ONE already-resolved playlist ordered by
    # position (SELECT stable_id, position FROM playlist_memberships WHERE
    # playlist_id = ?). Membership rows are only ever tombstoned as a set when
    # their whole playlist is deleted (StateWriter edits via hard REPLACE), and
    # a deleted playlist's play order is not requested. When membership-level
    # tombstoning firms up (design_decision_08.md point 8b, open), the owner
    # should add the filter; flagged in the round 4 lane report.
    ("apps/shared/play_orders/store.py", "playlist_memberships"),

    # Spotify importer writer probe (merged from main Sun 31 Aug 2026). A
    # PK-exact existence check a WRITER makes to choose INSERT vs UPDATE, not
    # a listing. (Its tracks twin, _upsert_synthetic_track, left this list
    # with LIBM-140: it now reads deleted_at and leaves a removed placeholder
    # removed instead of reactivating it.)
    #   ensure_odj_link: SELECT 1 FROM playlists WHERE playlist_id=? -- confirms
    #   the ODJ twin still exists before reusing it; the caller
    #   (_mirror_membership_to_odj) reactivates a tombstoned twin via its
    #   stamped UPDATE (deleted_at=NULL).
    ("apps/spotify/state_aux.py", "playlists"),
    # e2e test fixture, not a production read path: deckload_fixture_core lists
    # tracks to load onto decks in a webkit fixture whose DB it builds itself
    # and never tombstones anything (moved from deckload_fixture.py in #10955).
    ("apps/webui/frontend/tests/e2e/support/deckload_fixture_core.py", "tracks"),
    # e2e test fixture, not a production read path: lyrics_words_fixture
    # builds and owns its own throw-away sqlite DB and never tombstones a
    # row. Its only tracks read is a PK-exact rename lookup of a row it
    # just inserted itself.
    ("apps/webui/frontend/tests/e2e/support/lyrics_words_fixture.py", "tracks"),
    # CLOUDSYNC-07 identity collapse. Remap must see every membership that
    # still names the loser PK, including tombstones: a deleted membership
    # that stayed on the loser would CASCADE-delete when the loser tracks
    # row is dropped, and the survivor would not inherit it. The sync layer
    # is the case the guard's own error text names as a valid exemption.
    ("apps/sync_hub/engine_identity.py", "playlist_memberships"),
    # _replace_members: an FK-existence probe (SELECT 1 FROM tracks WHERE
    # stable_id = ?) deciding whether to insert a membership row, not a
    # listing. ADR 04 c5 makes the member list part of the winning
    # playlist's CONTENT, so the sync layer must write it exactly as the
    # LWW winner specified, tombstoned member tracks included -- the same
    # "sync layer must see tombstones" carve-out as engine_identity.py above.
    # Filtering here (round 5 trunk-red fix, Mon 14 Sep 2026) made the
    # stored bundle depend on this machine's own delivery-order history of
    # the track's tombstone, so two machines holding the identical winning
    # playlist version could diverge on playlist_memberships -- the
    # persistent digest mismatch test_fleet_converges_to_the_lww_oracle
    # caught. See tests/cloudsync/test_replace_members_soft_delete.py.
    ("apps/sync_hub/engine_apply.py", "tracks"),
})


def test_every_synced_table_read_filters_deleted_at_or_is_allowlisted() -> None:
    """Round 4 R5: the read-side guard. A file that SELECTs a synced table
    must filter ``deleted_at`` on a read of that table, or carry a reviewed
    exemption in ``_ALLOWED_UNFILTERED_READS``. This is what stops 4b's tail
    from silently regrowing a listing that resurfaces a tombstoned row.
    """
    repo_root = Path(__file__).resolve().parents[2]
    unexpected: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for path in _apps_py_files(repo_root):
        rel = path.relative_to(repo_root).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        read, filtered = _synced_reads(_iter_sql_strings(tree))
        for table in read - filtered:
            seen.add((rel, table))
            if (rel, table) not in _ALLOWED_UNFILTERED_READS:
                unexpected.append((rel, table))

    assert not unexpected, (
        "synced-table read with no deleted_at filter and no exemption: "
        f"{sorted(unexpected)}. Add `WHERE deleted_at IS NULL` to the read "
        "(see apps/webui/server/search_index.py), or -- only if the read must "
        "see tombstones (a writer, the sync layer, an admin dump, a derived "
        "DB) -- add it to _ALLOWED_UNFILTERED_READS with the reason."
    )

    # Keep the exemption list honest: an entry no longer matched by any real
    # read is stale and must be pruned, exactly like _ALLOWED_HARD_DELETES.
    stale = _ALLOWED_UNFILTERED_READS - seen
    assert not stale, (
        f"allowlisted unfiltered read(s) no longer found in source: "
        f"{sorted(stale)}. Remove them from _ALLOWED_UNFILTERED_READS."
    )

