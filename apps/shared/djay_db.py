"""Read-only reader for Algoriddim djay Pro's ``MediaLibrary.db`` (v2).

Format: YapDatabase (plain sqlite) keyed-collection store, with values encoded
in a proprietary **TSAF** binary format. See ``docs/djay_db_schema_v2.md`` for
full format notes.

v2 upgrades (Phase 2 / SYNC-01):
  * Fixed the ``0x13`` float32 advance bug (was ``i += 9`` → now ``i += 8``).
  * ``extract_rating_from_tsaf`` schema-indexed ``rating`` when present, else legacy
    tail scan (``0x0f <uint8 1-5>`` in last 30 bytes).
  * ``extract_float32_before_field`` for numeric fields like ``duration``.
  * ``iter_tracks`` joins ``localMediaItemLocations`` + ``globalMediaItemLocations``
    against ``mediaItemUserData`` by UUID to surface ``rating`` + ``play_count``.
  * ``iter_playlists`` resolves ``view_mediaItemPlaylistView_page.data`` int64-LE
    arrays into ordered ``track_uuids`` lists.

This reader is ALWAYS read-only. All writes live in ``apps/sync/*`` (Phase 2 / 3 / 4).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass
from apps.shared.djay_db_read import (  # noqa: F401
    _DJAY_KEY_IDX_TO_STD,
    _analysis_from_tsaf_blob,
    _djay_key_idx_to_camelot,
    _extract_bool_marker,
    _fields_to_cue,
    _iter_analysis_from_secondary_index,
    _iter_rowid_index_rows,
    _iter_uuid_index_rows,
    _loop_length_msec,
    _mediaitem_tags_by_uuid,
    _normalised_analysis_row,
    iter_analysis,
    iter_cues,
    parse_cues_from_blob,
    parse_cues_with_loss,
)
from apps.shared.djay_db_tsaf import (  # noqa: F401
    _CUE_CLASS,
    _LOOP_CLASS,
    _NAME_KEY_FOLLOWS,
    _TOP_LEVEL_FIELDS,
    AmbiguousRatingFieldError,
    DjayPlaylist,
    DjayTrack,
    _connect_ro,
    _file_uri_to_path,
    _iter_mediaitem_user_data,
    _playlist_membership,
    _rowid_to_uuid_map,
    _tsaf_kv,
    _tsaf_parse_cue_element,
    _tsaf_scan_array,
    _tsaf_schema_field_names,
    extract_color_index_from_tsaf,
    extract_float32_before_field,
    extract_rating_from_tsaf,
    extract_schema_indexed_uint8,
    extract_strings_from_tsaf,
    locate_color_index_value_offset,
    locate_rating_value_offset,
    read_rating_value_from_tsaf,
)

# ----- Write-path safety contract (INFRA-02) ----------------------------
#
# This module is read-only by construction (``_connect_ro`` opens the djay DB
# with ``mode=ro&immutable=1``). There are currently **zero** write-capable
# functions, and that is enforced below.
#
# If a future contributor adds a function that mutates the djay database, they
# MUST:
#   1. Add its name to ``_REQUIRES_SAFETY_SESSION``.
#   2. Give it a ``safety_session`` parameter (validated at runtime below).
#   3. Route all writes through the safety-session guard in ``apps/sync``.
#
# The module-level assertion at import time guarantees the contract cannot
# silently drift: if the set is non-empty, every listed function must exist
# in this module and must accept ``safety_session``.
_REQUIRES_SAFETY_SESSION: frozenset[str] = frozenset()


def _enforce_write_path_contract() -> None:
    """Validate the write-path contract at import time.

    For every name in :data:`_REQUIRES_SAFETY_SESSION`, require that:

    * the function exists in this module, and
    * it accepts a parameter named ``safety_session``.

    Raises ``RuntimeError`` at import time if the contract is violated, so
    drift is caught before any caller can bypass the safety rails.
    """
    import inspect

    mod_globals = globals()
    for name in _REQUIRES_SAFETY_SESSION:
        fn = mod_globals.get(name)
        if fn is None or not callable(fn):
            raise RuntimeError(
                f"djay_db write-path contract violated: {name!r} listed in _REQUIRES_SAFETY_SESSION but not defined"
            )
        sig = inspect.signature(fn)
        if "safety_session" not in sig.parameters:
            raise RuntimeError(
                f"djay_db write-path contract violated: {name!r} must accept a 'safety_session' parameter"
            )


def iter_tracks(db_path: Path) -> Iterator[DjayTrack]:
    """Yield every track (local + streaming) from the djay library.

    Merges ``localMediaItemLocations`` + ``globalMediaItemLocations`` and
    joins against ``mediaItemUserData`` by UUID so each ``DjayTrack`` carries
    its rating + play-count + color index + duration.
    """
    con = _connect_ro(db_path)
    try:
        user_by_uuid = _iter_mediaitem_user_data(con)
        query = (
            "SELECT collection, key, data FROM database2 "
            "WHERE collection IN ('localMediaItemLocations', 'globalMediaItemLocations')"
        )
        for collection, row_key, data in con.execute(query):
            kv = _tsaf_kv(data)
            uuid = kv.get("uuid") or row_key or ""
            source = kv.get("sourceURIs", "") or ""
            is_local = collection == "localMediaItemLocations" or source.startswith("file://")
            file_path = _file_uri_to_path(source) if is_local else None
            duration_s = extract_float32_before_field(data, b"duration")
            user = user_by_uuid.get(uuid, {})
            yield DjayTrack(
                uuid=uuid,
                title=kv.get("title", "") or "",
                artist=kv.get("artist", "") or "",
                isrc=kv.get("isrc", "") or "",
                source_uri=source,
                file_path=file_path,
                is_local=is_local,
                rating=user.get("rating", 0),
                duration_s=duration_s,
                play_count=user.get("play_count", 0),
                color_index=user.get("color_index"),
            )
    finally:
        con.close()


def iter_playlists(db_path: Path) -> Iterator[DjayPlaylist]:
    """Yield every playlist from ``mediaItemPlaylists`` + resolved membership.

    Membership comes from ``view_mediaItemPlaylistView_page.data`` (packed
    int64-LE arrays of ``database2.rowid``). Playlists whose UUID is not
    found in the page view are still yielded with ``track_uuids=[]``.
    """
    con = _connect_ro(db_path)
    try:
        membership = _playlist_membership(con)
        query = "SELECT key, data FROM database2 WHERE collection = 'mediaItemPlaylists'"
        for row_key, data in con.execute(query):
            kv = _tsaf_kv(data)
            uuid = kv.get("uuid") or row_key or ""
            parent = kv.get("parentUUID") or kv.get("parent")
            yield DjayPlaylist(
                uuid=uuid,
                name=kv.get("name", "") or "",
                type=kv.get("type", "") or "",
                parent_uuid=parent if parent else None,
                track_uuids=list(membership.get(uuid, []) or membership.get(row_key, [])),
            )
    finally:
        con.close()


__all__ = [
    "AmbiguousRatingFieldError",
    "DjayPlaylist",
    "DjayTrack",
    "_tsaf_kv",
    "_tsaf_parse_cue_element",
    "_tsaf_scan_array",
    "extract_color_index_from_tsaf",
    "extract_float32_before_field",
    "extract_rating_from_tsaf",
    "extract_schema_indexed_uint8",
    "extract_strings_from_tsaf",
    "locate_color_index_value_offset",
    "iter_analysis",
    "iter_cues",
    "iter_playlists",
    "iter_tracks",
    "locate_rating_value_offset",
    "read_rating_value_from_tsaf",
    "parse_cues_from_blob",
    "parse_cues_with_loss",
]


# ----- Contract enforcement (runs at import time) -----------------------

_enforce_write_path_contract()


# ----- Smoke block -------------------------------------------------------


def _smoke_main() -> None:
    """Rich summary smoke test. Copies live DB into working copy first.

    Run via ``python -m apps.shared.djay_db``.
    """
    from collections import Counter

    from rich.console import Console
    from rich.table import Table

    from . import paths

    console = Console(width=120)
    copied = paths.copy_live_dbs()
    target = copied.get("djay")
    if target is None:
        console.print(f"[yellow]djay live DB not present at {paths.DJAY_LIVE_DB}; nothing to smoke-test.[/yellow]")
        return
    console.print(f"[green]Reading[/green] {target}")
    tracks = list(iter_tracks(target))
    playlists = list(iter_playlists(target))

    local = [t for t in tracks if t.is_local]
    streaming = [t for t in tracks if not t.is_local]
    rating_dist = Counter(t.rating for t in tracks)
    with_duration = [t for t in tracks if t.duration_s]

    table = Table(title="djay library summary (v2)")
    table.add_column("metric")
    table.add_column("value", justify="right")
    table.add_row("total tracks", str(len(tracks)))
    table.add_row("local", str(len(local)))
    table.add_row("streaming", str(len(streaming)))
    table.add_row("with duration", str(len(with_duration)))
    for star in sorted(k for k in rating_dist if k > 0):
        table.add_row(f"rated {star}-star", str(rating_dist[star]))
    table.add_row("rated (total)", str(sum(v for k, v in rating_dist.items() if k > 0)))
    table.add_row("playlists", str(len(playlists)))
    non_empty = [p for p in playlists if p.track_uuids]
    table.add_row("playlists with members", str(len(non_empty)))
    console.print(table)


if __name__ == "__main__":  # pragma: no cover
    _smoke_main()
