"""Bulk row hydration for the browser listing read model (T3b S3 / C5).

Verbatim move of the ``rb_vendor.py`` "bulk row hydration" cluster
(``private-path-redacted`` item 15, ``services/track_rows.py``
target -- landed here under ``rb_vendor_pkg`` because T3b wave 0/1 (S0's
``opendj/adapters/rekordbox`` package + facade) has not merged yet; the
facade re-export in ``rb_vendor.py`` keeps every caller unchanged either
way). ``build_track_rows`` joins state.db, master.plain.db, ETags, and stem
summaries into the browser read model -- contract items 1-4.

The two sideways imports the map calls out (``.etag.compute_etag`` and
``.stem_artifacts.bulk_stem_summaries``, previously function-local at
``rb_vendor.py:1152-1153``) are promoted to top-level here: neither module
imports back into ``rb_vendor`` or this package, so there is no cycle.

The path/DB helpers and the ``RbContent``/``RbRowMeta`` dataclasses used to
be reached through a function-local ``from .. import rb_vendor``, because
``rb_vendor.py`` still owned them and imports ran both ways. T3b wave 4 moved
them to ``apps/adapters/rekordbox/`` (config, errors, models, paths), so the
references are ordinary top-level imports and the deferred lookups are gone.

``config`` is imported as a module, never ``from config import STATE_DB``:
those constants are rebindable overrides and a by-value import would freeze
whichever value was current at import time. See that module's docstring.
"""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from apps.adapters.rekordbox import config
from apps.adapters.rekordbox.errors import _open_ro
from apps.adapters.rekordbox.models import RbContent, RbRowMeta
from apps.adapters.rekordbox.paths import (
    bulk_local_artwork_available,
    is_streaming_path,
    local_artwork_available,
)
from apps.analysis import selection
from apps.analysis.bpm_status import UNMEASURED_BPM_STATUSES
from apps.analysis_beatgrid import mik_grid
from apps.analysis_beatgrid.grid_quality import grid_quality_message
from apps.analysis_key import key_guess
from apps.analysis_waveform.local_waveform import local_preview_strip, local_strip_ids
from apps.cloud import offload as cloud_offload
from apps.cloud import stem_index, transfer_status
from apps.genre_infer import display as genre_display
from apps.genre_infer import jev_store
from apps.library_wheel.http import build_service
from apps.lyrics import store as lyric_store
from apps.reconcile.http import flags_by_stable_id
from apps.shared import audio_quality, remote_status
from apps.shared._tagreader import HAS_TAG_READER
from apps.shared.job_store import JobStoreListLike
from apps.shared.mik_energy import readable_mik_energy
from apps.shared.mik_tags import MikTagValues
from apps.shared.platform_paths import AssetResolver, is_streaming_row, streaming_provider
from apps.shared.state import grid_edit, key_edit, play_log, sync_stamp, tempo_pick
from apps.shared.state.tempo_pick import TempoPick
from apps.tags.http import ProposalStore, StorePaths
from apps.webui.server import library_playable
from apps.webui.soft_deletes import has_soft_deletes

from .. import audio_quality_store, grid_quality_store, mik_tag_cache
from ..etag import compute_etag
from ..stem_artifacts import bulk_stem_summaries
from .anlz import demucs_vocals_payload, preview_strip

_LIBRARY_WHEEL = build_service()
from apps.spotify.track_sources import TrackSource, derived_source, sources_for_tracks, wire_source

from .availability import (
    PENDING,
    PROBE_BUDGET_ROW_HYDRATION,
    PROBE_BUDGET_TREE_SUMMARY,
    AvailabilityProbeMode,
    FileAvailabilityStatus,
    PathProbeResult,
    ProbeBudget,
    bulk_file_exists,
    bulk_file_size,
    bulk_probe_paths,
    classify_rows,
    local_paths,
    sids_without_availability_row,
    status_to_file_exists,
)
from .lyric_line_counts import bulk_indexed_line_counts
from .own_lane_store import state_conn_ro
from .row_assets import bulk_rb_row_assets, rb_artwork_facts

# Private to this module's chunking helper alone (moved from rb_vendor.py's
# preamble, where it had exactly one use site: _chunked's default arg, which
# is evaluated at def time and so cannot reach across the rb_vendor/
# rb_vendor_pkg boundary without reintroducing the cycle described above).
_SQL_CHUNK: int = 500  # keep IN (...) under SQLite's var cap

GENRE_REASON_TAG_READER_MISSING = (
    "genre unavailable: the tinytag tag reader is not importable (reinstall: uv sync)"
)
GENRE_REASON_NO_FILE_TAG = "no genre tag in file metadata"
GENRE_REASON_NO_REKORDBOX_GENRE = "no genre in rekordbox"
# GENRE-04: tells the frontend not to fill the cell from lazily loaded rekordbox
# metadata; mirrored in frontend src/lib/rb/genre-source.ts.
GENRE_REASON_LIBRARY_TAG_HIDDEN = "the genre precedence leaves out the library tag, and no source in it has a genre"


def _chunked(seq: Sequence[str], size: int = _SQL_CHUNK) -> Iterator[Sequence[str]]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def bulk_rb_meta(
    stable_ids: Sequence[str], *, state_db_path: Path | None = None
) -> dict[str, RbRowMeta]:
    """Bulk stable_id -> rekordbox row meta (folder/anlz/comment/genre).

    One chunked query against state.db (vendor mapping) + one against
    master.plain.db (djmdContent) instead of a per-row resolve. Missing
    state.db means no vendor mappings can exist (make_backend would be on
    InMemoryBackend) -- an empty result is the true state, not a fallback.
    ``state_db_path`` names the app's own state database when it serves one
    other than the process default. The reads themselves are
    :func:`rb_meta_from_state`'s, shared with the library playable scan.
    """
    ids = list(dict.fromkeys(stable_ids))
    state_path = state_db_path if state_db_path is not None else config.STATE_DB
    if not ids or not state_path.exists():
        return {}
    state = _open_ro(state_path, "STATE_DB")
    try:
        return rb_meta_from_state(state, ids)
    finally:
        state.close()


def rb_meta_from_state(
    state: sqlite3.Connection, stable_ids: Sequence[str]
) -> dict[str, RbRowMeta]:
    """Rekordbox row meta for ``stable_ids``, mapped through ``state``'s own
    ``track_vendor_ids``: the ONE reader behind the playlist badges and the
    library playable scan (LIBM-184), so the two cannot read FolderPath apart.

    A missing master.plain.db while mappings exist fails loudly via
    :func:`apps.adapters.rekordbox.errors._open_ro`. Ids without a live
    mapping/content row are absent from the result (real states:
    non-rekordbox track, deleted row, tombstoned mapping). The vendor-mapping
    query filters `deleted_at IS NULL` to match
    `apps.adapters.rekordbox.paths.resolve_content`'s own predicate (#736
    review) -- a tombstoned track_vendor_ids row can outlive the djmdContent
    row it once pointed at, and this must call that unmapped the same way
    the write path does, or has_rb_mapping reports True for a track
    resolve_content will refuse. A pre-v7 state.db has no tombstones on that
    table, so every mapping row there is live.
    """
    ids = list(dict.fromkeys(stable_ids))
    if not ids:
        return {}
    live = " AND deleted_at IS NULL" if has_soft_deletes(state, "track_vendor_ids") else ""
    vendor_by_sid: dict[str, str] = {}
    for chunk in _chunked(ids):
        placeholders = ",".join("?" * len(chunk))
        for sid, vid in state.execute(
            "SELECT stable_id, vendor_id FROM track_vendor_ids "
            f"WHERE vendor = 'rekordbox'{live} "
            f"AND stable_id IN ({placeholders})",
            tuple(chunk),
        ):
            vendor_by_sid[str(sid)] = str(vid)
    if not vendor_by_sid:
        return {}

    master = _open_ro(config.MASTER_PLAIN_DB, "MASTER_DB")
    try:
        content_by_vid: dict[str, tuple[Any, ...]] = {}
        vendor_ids = sorted(set(vendor_by_sid.values()))
        columns = _content_columns(master)
        date_created = _content_column_or_null(columns, "DateCreated")
        color_id = _content_column_or_null(columns, "ColorID")
        for chunk in _chunked(vendor_ids):
            placeholders = ",".join("?" * len(chunk))
            for vid, folder, image, adp, comment, genre, play_count, created, color in master.execute(
                "SELECT c.ID, c.FolderPath, c.ImagePath, c.AnalysisDataPath, c.Commnt, "
                f"       g.Name, c.DJPlayCount, {date_created}, {color_id} "
                "FROM djmdContent c "
                "LEFT JOIN djmdGenre g "
                "       ON g.ID = c.GenreID AND g.rb_local_deleted = 0 "
                # Unary + keeps rb_local_deleted off the index: rekordbox indexes
                # it, and without stats sqlite picks that index over the ID key,
                # walking every live row per page instead of seeking the ids.
                f"WHERE c.ID IN ({placeholders}) AND +c.rb_local_deleted = 0",
                tuple(chunk),
            ):
                content_by_vid[str(vid)] = (folder, image, adp, comment, genre, play_count, created, color)
    finally:
        master.close()

    out: dict[str, RbRowMeta] = {}
    for sid, vid in vendor_by_sid.items():
        content = content_by_vid.get(vid)
        if content is None:
            continue
        folder, image, adp, comment, genre, play_count, created, color = content
        out[sid] = RbRowMeta(
            vendor_id=vid,
            folder_path=folder or None,
            analysis_data_path=adp or None,
            comment=comment or None,
            genre=genre or None,
            play_count=int(play_count or 0),
            image_path=image or None,
            date_created=created or None,
            color_id=_rb_color_id(color),
        )
    return out


def _content_columns(master: sqlite3.Connection) -> set[str]:
    """The djmdContent column names of this master.db."""
    return {str(row[1]) for row in master.execute("PRAGMA table_info(djmdContent)")}


def _content_column_or_null(columns: set[str], name: str) -> str:
    """A djmdContent select expression, NULL on a schema without the column.

    Every rekordbox 6/7 master.db has DateCreated and ColorID; minimal test fixtures
    and stripped exports may not, and their rows simply have no such value.
    """
    return f"c.{name}" if name in columns else "NULL"


def _rb_color_id(value: Any) -> int | None:
    """A rekordbox ColorID 1..8, or None for 0, null or anything out of range."""
    try:
        color = int(value)
    except (TypeError, ValueError):
        return None
    return color if 1 <= color <= 8 else None


def effective_color_id(track: Any, rekordbox_color_id: int | None) -> int | None:
    """Issue #9737: the Colour cell: an Open DJ colour edit (a set or a clear) wins, else rekordbox's."""
    if track.color_id is not None or "color_id" in track.provenance:
        return track.color_id
    return rekordbox_color_id


def date_added_day(own_created_at: str | None, rekordbox_created: str | None) -> str | None:
    """LIBUX-13803: the Date Added cell, YYYY-MM-DD: the earlier of Open DJ's and rekordbox's added day.

    A rekordbox import stamps ``tracks.created_at`` with the import moment, so the
    rekordbox DateCreated (when the DJ really added it) is the earlier, truer day;
    a track with neither, or only unparseable values, has no date.
    """
    days = [day for day in (_iso_day(own_created_at), _iso_day(rekordbox_created)) if day]
    return min(days) if days else None


def row_sources(
    stored: list[TrackSource] | None, *, has_rb_mapping: bool, file_path: str | None
) -> list[dict[str, Any]]:
    """LIBUX-16794: a row's Source cell data; stored sources, else the derived one, else none."""
    if stored:
        return [wire_source(source) for source in stored]
    derived = derived_source(has_rb_mapping=has_rb_mapping, file_path=file_path)
    return [] if derived is None else [wire_source(derived)]


def latest_played_at(imported: str | None, logged: str | None) -> str | None:
    """LIBUX-13845: the later of a track's imported last play and its newest play-log entry.

    Mirrors ``GET /tracks/{sid}/plays`` ``last_played_at``; an unparseable value
    loses to a parseable one, and a track with neither has never been played.
    """
    if imported is None or logged is None:
        return logged if imported is None else imported
    try:
        imported_at = sync_stamp.parse_canonical(imported)
    except sync_stamp.SyncStampError:
        return logged
    try:
        logged_at = sync_stamp.parse_canonical(logged)
    except sync_stamp.SyncStampError:
        return imported
    return logged if logged_at >= imported_at else imported


def _iso_day(value: str | None) -> str | None:
    """The YYYY-MM-DD prefix of an ISO date or timestamp, or None when it is not one."""
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()[:10]).isoformat()
    except ValueError:
        return None


def _folder_by_sid(
    stable_ids: Sequence[str],
    state_file_paths: Mapping[str, str | None],
    metas: Mapping[str, RbRowMeta],
) -> dict[str, str | None]:
    """Rekordbox FolderPath when mapped, else the state-layer file_path."""
    return {
        sid: metas[sid].folder_path if metas.get(sid) is not None else state_file_paths.get(sid)
        for sid in stable_ids
    }


def bulk_availability_status(
    stable_ids: Sequence[str],
    state_file_paths: Mapping[str, str | None],
    metas: Mapping[str, RbRowMeta] | None = None,
    *,
    probe_mode: AvailabilityProbeMode = AvailabilityProbeMode.ROW_HYDRATION,
    folder_probed: Mapping[str, PathProbeResult] | None = None,
    selected_probes: dict[str, PathProbeResult] | None = None,
    budget: ProbeBudget | None = None,
    state_db_path: Path | None = None,
) -> dict[str, FileAvailabilityStatus]:
    """``file_availability`` per stable_id: the primary path (FolderPath when
    mapped, else the state-layer file_path) and every ``track_locations``
    alternate, all under ONE probe budget. ``folder_probed`` lets a caller
    reuse primary results it already paid for; pass the same ``budget``."""
    if metas is None:
        metas = bulk_rb_meta(stable_ids, state_db_path=state_db_path)
    folder_by_sid = _folder_by_sid(stable_ids, state_file_paths, metas)
    budget = budget if budget is not None else ProbeBudget(probe_mode)
    # An unchecked track (no track_availability row) must not become present
    # from a copied path_availability index. Row hydration stats the path
    # inside the request budget. The playlist tree keeps its zero-stat
    # budget: those ids come back pending, so available_count skips them.
    unchecked = sids_without_availability_row(list(folder_by_sid), state_db_path=state_db_path)
    if folder_probed is None:
        trusted_paths = local_paths(
            path for sid, path in folder_by_sid.items() if sid not in unchecked
        )
        folder_probed = dict(
            bulk_probe_paths(trusted_paths, budget=budget, state_db_path=state_db_path)
        )
        if unchecked:
            folder_probed.update(
                bulk_probe_paths(
                    local_paths(folder_by_sid[sid] for sid in unchecked),
                    budget=budget,
                    trust_index=False,
                    state_db_path=state_db_path,
                )
            )
    elif unchecked:
        folder_probed = dict(folder_probed)
        folder_probed.update(
            bulk_probe_paths(
                local_paths(folder_by_sid[sid] for sid in unchecked),
                budget=budget,
                trust_index=False,
                state_db_path=state_db_path,
            )
        )
    return classify_rows(
        folder_by_sid,
        folder_probed,
        budget,
        distrust_index_sids=unchecked,
        selected_probes=selected_probes,
        state_db_path=state_db_path,
    )


def bulk_availability(
    stable_ids: Sequence[str],
    state_file_paths: Mapping[str, str | None],
    metas: Mapping[str, RbRowMeta] | None = None,
    *,
    state_db_path: Path | None = None,
) -> dict[str, bool]:
    """``file_exists`` per stable_id as a plain bool.

    A bool cannot say "pending", so this is a FULL scan (see the
    availability module docstring): True only when a copy is present.
    """
    statuses = bulk_availability_status(
        stable_ids,
        state_file_paths,
        metas,
        probe_mode=AvailabilityProbeMode.FULL_SCAN,
        state_db_path=state_db_path,
    )
    return {sid: status == "present" for sid, status in statuses.items()}


def bulk_availability_for_playlist_summary(
    stable_ids: Sequence[str],
    state_file_paths: Mapping[str, str | None],
    *,
    state_db_path: Path | None = None,
) -> dict[str, FileAvailabilityStatus]:
    """Index-backed availability for playlist tree ``available_count``:
    zero in-request stats, stale answers refreshed in the background."""
    return bulk_availability_status(
        stable_ids,
        state_file_paths,
        probe_mode=AvailabilityProbeMode.TREE_SUMMARY,
        state_db_path=state_db_path,
    )


def _quality_for(
    path: str | None,
    result: PathProbeResult | None,
    duration_ms: int | None,
) -> dict:
    if not path:
        return audio_quality.classify(None, None).as_dict()
    if is_streaming_path(path):
        # Streaming rows (Tidal/SoundCloud/Spotify) have no local file.
        return audio_quality.Quality(
            None, None, "", False, "streaming track, no local file"
        ).as_dict()
    suffix = Path(path).suffix.lower()
    if result is None or result.status == PENDING:
        return audio_quality.Quality(None, None, suffix, False, "availability pending").as_dict()
    if result.materialised_size is None:
        return audio_quality.Quality(None, None, suffix, False, "file missing").as_dict()
    return audio_quality.classify(path, duration_ms, result.materialised_size).as_dict()


def bulk_quality(
    stable_ids: Sequence[str],
    folder_by_sid: Mapping[str, str | None],
    duration_ms_by_sid: Mapping[str, int | None],
    *,
    probe_mode: AvailabilityProbeMode = AvailabilityProbeMode.ROW_HYDRATION,
    probed: Mapping[str, PathProbeResult] | None = None,
) -> dict[str, dict]:
    """Venue-rung quality dict per stable_id (apps.shared.audio_quality).

    Sizes come from the SAME budgeted probe that answers file_availability
    (pass ``probed`` to reuse it) -- so a 1000-row listing pays no extra
    stat for the badge. Streaming URIs, missing files and pending paths get
    an honest UNKNOWN rather than a guessed rung.
    """
    if probed is None:
        probed = bulk_probe_paths(local_paths(folder_by_sid.values()), probe_mode=probe_mode)
    return {
        sid: _quality_for(
            folder_by_sid.get(sid), probed.get(folder_by_sid.get(sid) or ""),
            duration_ms_by_sid.get(sid),
        )
        for sid in stable_ids
    }


def _state_text(track: Any, field_name: str) -> str | None:
    """Return a string-valued import-time state field without coercion."""
    field = track.provenance.get(field_name)
    return field.value if field is not None and isinstance(field.value, str) else None


def _editable_text(track: Any, field_name: str, vendor_value: str | None) -> str | None:
    field = track.provenance.get(field_name)
    if field is not None and field.source in ("webui", "user") and isinstance(field.value, str):
        return field.value
    if vendor_value:
        return vendor_value
    return _state_text(track, field_name)


def _genre_for_display(
    track: Any, meta: RbRowMeta | None, row_genres: genre_display.RowGenres | None = None
) -> tuple[str | None, str | None, str | None]:
    """Return (genre, genre_source, genre_reason). A real genre suppresses any reason.

    GENRE-04: the one genre shown is the first provider in the configured
    precedence with a value: ``user`` (typed in the library), a stored finding
    (``beatport``, ``odj-fused``, ...) or ``library-tag`` (rekordbox, then the
    file tag). Issue #13301: ``library-tag`` on unmapped rows is the hover
    provenance for folder-imported genres; missing genres use tinytag vs no-tag
    reasons from the constants below, never mutagen install hints.
    """
    field = track.provenance.get("genre")
    if field is not None and field.source == "user":
        return field.value, "user", None
    typed = field is not None and field.source in ("webui", "user") and isinstance(field.value, str)
    user_genre = field.value if typed else None
    # library-tag is rekordbox, then the imported file tag; never the user's edit,
    # so leaving `user` out of the precedence really hides it.
    library_genre = (meta.genre if meta is not None else None) or (None if typed else _state_text(track, "genre"))
    row_genres = row_genres or genre_display.RowGenres()
    chosen = row_genres.chosen(track.stable_id, user_genre=user_genre, library_genre=library_genre)
    if chosen is not None:
        return chosen.genre, chosen.provider, None
    if not row_genres.shows_library_tag:
        return None, None, GENRE_REASON_LIBRARY_TAG_HIDDEN
    if meta is not None:
        return None, None, GENRE_REASON_NO_REKORDBOX_GENRE
    if not HAS_TAG_READER:
        return None, None, GENRE_REASON_TAG_READER_MISSING
    return None, None, GENRE_REASON_NO_FILE_TAG


_BPM_SOURCE_LABELS: dict[str, str] = {
    "rekordbox": "Rekordbox beatgrid",
    "own_beatgrid": "Own beatgrid analysis",
    "mik": "Mixed In Key",
    "energy_peak": "Energy peak detection",
    "librosa": "Librosa tempo",
    "essentia": "Essentia rhythm",
}


def _bpm_analytics_wire(track: Any) -> dict[str, Any]:
    """Beatgrid/BPM lane provenance for library hover (LIBUX-21)."""
    field = track.provenance.get("bpm")
    if field is None:
        return {}
    out: dict[str, Any] = {}
    src = getattr(field, "source", None)
    if isinstance(src, str) and src:
        out["bpm_source"] = src
        out["bpm_method"] = _BPM_SOURCE_LABELS.get(src, src.replace("_", " "))
    conf = getattr(field, "confidence", None)
    if conf is not None:
        c = _valid_bpm_confidence(conf)
        if c is not None:
            out["bpm_confidence"] = c
        else:
            # Fail loud but scoped to this row (PR #4014, Sol P1): raising
            # here would 500 the whole library listing over one bad stored
            # value, while dropping it silently reads as "no confidence".
            out["bpm_confidence_error"] = (
                f"invalid stored bpm confidence {conf!r}: expected a number from 0 to 1"
            )
    return out


def _valid_bpm_confidence(conf: Any) -> float | None:
    """Return the confidence as a float in [0, 1], or None when it is invalid."""
    if isinstance(conf, bool):
        return None
    try:
        c = float(conf)
    except (TypeError, ValueError):
        return None
    return c if math.isfinite(c) and 0.0 <= c <= 1.0 else None


def _scalar_lane_display(
    track: Any,
    field_name: str,
) -> tuple[str | None, str, str | None]:
    """Return (cell value, status, reason) for a projected scalar lane."""
    field = track.provenance.get(field_name)
    if field is None:
        return None, "missing", f"{field_name} not analyzed"
    if field.status == "failed":
        reason = (
            field.reason
            if isinstance(field.reason, str) and field.reason
            else f"{field_name} analysis failed"
        )
        return None, "failed", reason
    if field.status == "missing":
        reason = (
            field.reason
            if isinstance(field.reason, str) and field.reason
            else f"{field_name} not analyzed yet"
        )
        return None, "missing", reason
    if field.status in UNMEASURED_BPM_STATUSES:
        # Analyzed, and no tempo was measured (issue #5986): the named status,
        # never a 0 that reads as a measured tempo. Its producer
        # (apps.analysis.bpm_status) always names the duration in the reason,
        # so a missing one is a producer bug, not something to paper over.
        if not (isinstance(field.reason, str) and field.reason):
            raise ValueError(
                f"{field_name} status {field.status!r} arrived without its duration reason"
            )
        return None, field.status, field.reason
    if field.status == "available-not-selected":
        reason = (
            field.reason
            if isinstance(field.reason, str) and field.reason
            else f"{field_name} available but not selected"
        )
        return field.value, "available-not-selected", reason
    value = field.value
    if field_name == "key" and value is not None and not isinstance(value, str):
        value = str(value)
    return value, "ok", None


def _energy_for_display(track: Any) -> tuple[int | None, str | None, str]:
    """Return the narrow-column value and its honest absence explanation.

    The browser's display scale is deliberately 1-9. Only a value imported
    from Mixed In Key is eligible: a computed/inferred value must never look
    like MIK data, and a MIK 10 must not be silently squeezed into nine.
    """
    field = track.provenance.get("energy")
    if field is None:
        return None, None, "no Mixed In Key energy has been imported"
    if field.source == "user":
        return int(field.value), "user", "Your own energy, 1-10 scale"
    if field.source != "mik":
        return None, None, f"source is {field.source}, not Mixed In Key"
    value = field.value
    energy = readable_mik_energy(value)
    if energy is None:
        is_whole_number = isinstance(value, (int, float)) and float(value).is_integer()
        if isinstance(value, bool) or not is_whole_number:
            return None, None, "Mixed In Key energy is not a whole number"
        return None, None, f"Mixed In Key value {int(value)} is outside the 1-9 display scale"
    return energy, "mik", "Mixed In Key energy, 1-9 display scale"


_REMIX_MARKER_RE = re.compile(
    r"\b(?:remix|bootleg|rework|refix|re-edit|flip|mashup|mash-up|vip)\b",
    re.IGNORECASE,
)
_EDIT_RE = re.compile(r"\bedit\b", re.IGNORECASE)
_RADIO_EDIT_RE = re.compile(r"\bradio\s+edit\b", re.IGNORECASE)


def is_remix_title(title: str | None) -> bool:
    """Title-marker remix heuristic for the browser 'Remixes' filter."""
    if title is None:
        return False
    if _REMIX_MARKER_RE.search(title) is not None:
        return True
    return _EDIT_RE.search(_RADIO_EDIT_RE.sub("", title)) is not None


def is_radio_edit_title(title: str | None) -> bool:
    """Radio edits are length trims, deliberately NOT remixes."""
    return title is not None and _RADIO_EDIT_RE.search(title) is not None


def _lyrics_summary(v: lyric_store.LyricVerdict, cached_lines: int | None) -> dict[str, Any]:
    return {
        "verdict": v.verdict,
        "effective": v.effective,
        "n_words": v.n_words,
        # VOCALS-FILTER-01: an unaligned track still has its fetched lines.
        "n_lines": v.n_lines if v.n_lines is not None else cached_lines,
        "has_words": v.words_content_hash is not None,
        "pct_witness_red": v.pct_witness_red,
        "source": v.source,
        "language_iso3": v.language_iso3,
        "override": v.override,
    }


def _cached_lyrics_summary(n_lines: int) -> dict[str, Any]:
    """A row with cached line lyrics but no ``lyric_verdict`` row yet (VOCALS-FILTER-01).

    The pipeline has not judged it, so the verdict is honestly ``unknown``; only
    the line count, read from the lyrics cache, is known.
    """
    return {
        "verdict": "unknown",
        "effective": "unknown",
        "n_words": None,
        "n_lines": n_lines,
        "has_words": False,
        "pct_witness_red": None,
        "source": None,
        "language_iso3": None,
        "override": None,
    }


def _row_lyrics(
    stable_id: str,
    verdicts: Mapping[str, lyric_store.LyricVerdict],
    cached_lines: Mapping[str, int],
) -> dict[str, Any] | None:
    verdict = verdicts.get(stable_id)
    if verdict is not None:
        return _lyrics_summary(verdict, cached_lines.get(stable_id))
    lines = cached_lines.get(stable_id)
    return _cached_lyrics_summary(lines) if lines else None


def _cloud_transfer_read_model(
    stable_ids: Sequence[str],
    *,
    jobs_store: JobStoreListLike | None = None,
) -> dict[str, transfer_status.CloudTransfer]:
    """Union durable locations with ephemeral transfer + active hydrate jobs."""
    result = transfer_status.transfers_for(stable_ids)
    if jobs_store is None:
        return result
    wanted = set(stable_ids)
    for job in jobs_store.list(limit=500):
        if job.get("kind") != "cloud.hydrate":
            continue
        if job.get("status") not in ("queued", "running"):
            continue
        payload = job.get("payload") or {}
        stable_id = payload.get("stable_id")
        if not isinstance(stable_id, str) or stable_id not in wanted:
            continue
        if stable_id in result:
            continue
        progress = job.get("progress")
        bytes_transferred = 0
        if isinstance(progress, (int, float)) and progress > 0:
            bytes_transferred = max(1, int(float(progress) * 100))
        result[stable_id] = transfer_status.CloudTransfer(
            direction="download",
            bytes_transferred=bytes_transferred,
            bytes_total=100 if bytes_transferred else None,
        )
    return result


def build_track_rows(
    tracks: Sequence[Any],
    *,
    jobs_store: JobStoreListLike | None = None,
    probe_mode: AvailabilityProbeMode = AvailabilityProbeMode.ROW_HYDRATION,
    data_dir: Path | None = None,
    with_row_assets: bool = True,
    state_db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Hydrated track rows (contract item 4) for playlist detail + listings.

    ``tracks`` are backend ``Track`` dataclasses in the order to render
    (playlist membership order / page order). One bulk vendor lookup, one
    cached stat pass and per-row cached preview extraction replace the
    old 29x per-row GET fan-out. Field names match the shared API
    contract exactly: title, artist, key, bpm, rating, duration_ms,
    genre, comments, etag, preview_b64, preview_max, file_exists,
    is_streaming, is_remote, has_remote_copy, cloud_transfer, spotify_pending,
    quality, play_count, vocals, stems,
    artwork_available, artwork_status.

    Pin ad59ac: a row's preview strip, vocals lookup and artwork check often
    resolve the exact same ``AnalysisDataPath`` independently, and a page of
    rows repeats that across rows too -- measured at 507 ``Path.resolve()``
    calls / 4,251 lstats for 50 rows against the live 8,558-track library.
    One :class:`~apps.shared.platform_paths.AssetResolver` is created here
    and threaded through every per-row lookup below, so each distinct asset
    path resolves once for this whole call and is discarded when it returns
    -- see that class's docstring for why a persistent, time-based cache was
    rejected on review instead.

    ``with_row_assets=False`` (LIBM-172, the library index) skips the per-row
    disk reads: the preview strip, the vocal regions, the cover verdict and the stem
    bundle summary. Those rows carry ``preview_b64``/``preview_max`` None, vocals
    ``not_analyzed``, artwork ``None``/``unresolved`` and stems None, and the browser
    fetches the real values for rows in view from ``POST /library/row-assets``.
    """
    resolver = AssetResolver()
    stable_ids = [t.stable_id for t in tracks]
    effective_state_db = state_db_path if state_db_path is not None else config.STATE_DB
    listing_proposals = ProposalStore(StorePaths(effective_state_db)).proposals_for_listing(stable_ids)
    # JEV genre guesses (GENRE-02): a sidecar beside state.db, cached by mtime.
    # JEV guesses come from the caller's library: every route passes the app's
    # configured data root (deps.get_library_data_dir). Direct callers with no
    # app fall back to the process-global one.
    jev_doc = jev_store.load_suggestions(
        data_dir if data_dir is not None else effective_state_db.parent.parent
    )
    # GENRE-04: one read of the precedence and the stored findings for these rows.
    # The routes pass the configured database (nested or flat layout); a direct
    # caller with no app falls back to the process-global one.
    row_genres = genre_display.load_for_rows(effective_state_db, stable_ids)
    cloud_transfers = _cloud_transfer_read_model(
        stable_ids, jobs_store=jobs_store
    )
    # KEY-GUESS-01: the best candidate of a declined key, served dimmed as "8A?".
    key_guesses = key_guess.load_key_guesses(
        effective_state_db,
        stable_ids, backend=key_guess.KEY_BACKEND, version=key_guess.KEY_VERSION,
    )
    # KEY-FALLBACK-01: Mixed In Key's tag values; the index serves only remembered ones.
    mik_by_sid = mik_tag_cache.mik_values(
        effective_state_db,
        {t.stable_id: t.file_path for t in tracks},
        read_missing=with_row_assets,
    )
    # KEY-10229: the key the user typed into the library cell wins over every source.
    key_edits = load_key_edits(effective_state_db, stable_ids)
    # OFFLOAD: offloaded rows stay listed and say so (spec e8da14b8 section 9).
    offloads = cloud_offload.offload_states(
        data_dir if data_dir is not None else effective_state_db.parent.parent, stable_ids
    )
    try:
        metas = bulk_rb_meta(stable_ids, state_db_path=effective_state_db)
    except TypeError:
        # Unit stubs are `lambda stable_ids: ...` and reject the kwarg.
        metas = bulk_rb_meta(stable_ids)
    state_file_paths = {t.stable_id: t.file_path for t in tracks}
    folder_by_sid = _folder_by_sid(stable_ids, state_file_paths, metas)
    # ONE budget for the whole request: primaries first, then the
    # track_locations alternates of rows whose primary is not present.
    budget = ProbeBudget(probe_mode)
    folder_probed = bulk_probe_paths(
        local_paths(folder_by_sid.values()),
        budget=budget,
        state_db_path=effective_state_db,
    )
    selected_probes: dict[str, PathProbeResult] = {}
    availability = bulk_availability_status(
        stable_ids,
        state_file_paths,
        metas,
        folder_probed=folder_probed,
        selected_probes=selected_probes,
        budget=budget,
        state_db_path=effective_state_db,
    )
    quality = bulk_quality(
        stable_ids,
        folder_by_sid,
        {t.stable_id: t.duration_ms for t in tracks},
        probed=folder_probed,
    )
    # The QLT letter (QLTSCAN-02): stored scan facts, one bulk read; sizes come
    # from the probe above and paths from the same resolution, so nothing is
    # stat-ed or decoded here. Path and size must match the scanned file.
    audio_quality_store.attach_grades(
        quality,
        {
            sid: selected_probes[sid].materialised_size if sid in selected_probes else None
            for sid in stable_ids
        },
        {
            sid: selected_probes[sid].resolved_path if sid in selected_probes else None
            for sid in stable_ids
        },
        {
            sid: selected_probes[sid].st_mtime_ns if sid in selected_probes else None
            for sid in stable_ids
        },
        effective_state_db,
    )
    stems = bulk_stem_summaries(stable_ids) if with_row_assets else {}
    # Stored beatgrid verdicts, one bulk read for the page (GRIDFLAG-02). The
    # scan writes them; this never parses a grid or runs the rule.
    # Stored tempo verdicts (issue #7879): same sidecar, one more bulk read.
    grid_verdicts, tempo_verdicts = (
        grid_quality_store.read_many(stable_ids),
        grid_quality_store.read_tempo_many(stable_ids),
    )
    remote_sids: set[str] = set()
    effective_data_dir = data_dir if data_dir is not None else effective_state_db.parent.parent
    cloudsync_on = library_playable.cloudsync_enabled(effective_data_dir)
    policy_configured = False
    lyric_verdicts: dict[str, lyric_store.LyricVerdict] = {}
    # Rows with no rekordbox mapping take their artwork verdict from the
    # state layer. One connection answers all of them (issue #3962); with no
    # state.db nothing is materialised here, the per-row function's False.
    unmapped_ids = list(dict.fromkeys(sid for sid in stable_ids if sid not in metas))
    local_artwork: dict[str, bool | None] = dict.fromkeys(unmapped_ids, False)
    # PLAYS-01: Open DJ's own plays, added to rekordbox's DJPlayCount below.
    own_plays: dict[str, play_log.OwnPlays] = {}
    # LIBUX-16794: the Source column, one bulk read of track_sources.
    stored_sources: dict[str, list[TrackSource]] = {}
    if effective_state_db.exists():
        state = _open_ro(effective_state_db, "STATE_DB")
        try:
            remote_sids = remote_status.sids_with_remote_copy(state, stable_ids)
            machine_id = sync_stamp.local_machine_id(state)
            policy_configured = library_playable.audio_policy_configured(state, machine_id)
            lyric_verdicts = lyric_store.bulk_verdicts(state, stable_ids)
            if with_row_assets:
                local_artwork = bulk_local_artwork_available(state, unmapped_ids)
            own_plays = play_log.bulk_own_plays(state, stable_ids)
            stored_sources = sources_for_tracks(state, stable_ids)
        finally:
            state.close()
    # VOCALS-FILTER-01: servable line counts from the lyric-search index for
    # every row the verdict table has no count for (one SELECT, no per-row file).
    cached_lines = bulk_indexed_line_counts(
        data_dir if data_dir is not None else effective_state_db.parent.parent,
        [
            sid
            for sid in stable_ids
            if sid not in lyric_verdicts or lyric_verdicts[sid].n_lines is None
        ],
    )
    mounted = remote_status.mounted_volumes()
    row_assets = bulk_rb_row_assets(metas, resolver=resolver) if with_row_assets else {}
    local_ids = _page_local_ids()
    # SRCFLAG-01..03: one read of the last scan per listing, never a scan here.
    source_flags = flags_by_stable_id(
        data_dir if data_dir is not None else effective_state_db.parent.parent
    )
    bundled_stable_ids = stem_index.bundled_stable_ids(effective_data_dir)
    rows: list[dict[str, Any]] = []
    for track in tracks:
        meta = metas.get(track.stable_id)
        folder = meta.folder_path if meta is not None else track.file_path
        # Strip precedence (ANLZ first, then the strip WE decoded, issues #735
        # and #4510) lives in row_preview_strip. A mapped row's ANLZ strip, PVDI
        # vocals and cover verdict come off the share root together,
        # remembered while those files are unchanged (LIBM-137,
        # row_assets.py), and are handed in rather than re-read. The demucs
        # fallback below stays live.
        preview_b64, preview_max, artwork_available, artwork_status, vocals = _row_disk_assets(
            track,
            meta,
            row_assets=row_assets if with_row_assets else None,
            resolver=resolver,
            local_ids=local_ids,
            local_artwork=local_artwork,
        )
        energy, energy_source, energy_reason = _energy_for_display(track)
        genre, genre_source, genre_reason = _genre_for_display(track, meta, row_genres)
        # The genre as tagged (a library edit, rekordbox, then the file),
        # whatever the shown genre is: the non-music filter reads this, so an
        # inferred genre never un-hides a rekordbox sample (LIBM-178).
        tag_genre = _editable_text(track, "genre", meta.genre if meta is not None else None)
        _, key_status, key_reason = _lane_or_track_value(track, "key", track.key)
        bpm_value, bpm_status, bpm_reason = _lane_or_track_value(track, "bpm", track.bpm)
        _, loudness_status, loudness_reason = _scalar_lane_display(track, "loudness_lufs")
        content = RbContent(
            stable_id=track.stable_id,
            vendor_id=meta.vendor_id if meta is not None else "",
            folder_path=folder,
            image_path=None,
            analysis_data_path=(meta.analysis_data_path if meta is not None else None),
            length_s=None,
            comment=None,
            genre=None,
        )
        # PVDI came off the share root with the strip (and degrades there).
        # Demucs is not part of that cache, so it stays a live lookup.
        if with_row_assets and vocals["status"] == "not_analyzed":
            demucs = demucs_vocals_payload(content, resolver=resolver)
            if demucs is not None:
                vocals = demucs
        file_availability = availability[track.stable_id]
        file_exists = status_to_file_exists(file_availability)
        streaming = is_streaming_row(folder, file_exists=file_exists is True)
        has_remote_copy = track.stable_id in remote_sids
        is_remote_flag = remote_status.is_remote_audio(
            is_streaming=streaming,
            is_awaiting_volume=remote_status.is_awaiting_volume(folder, mounted=mounted),
            has_local_audio=file_exists is True,
            has_remote_copy=has_remote_copy,
        )
        row_deck_load_refusal = library_playable.deck_load_refusal(
            local_present=file_exists is True,
            is_streaming=streaming,
            is_remote=is_remote_flag,
            has_remote_copy=has_remote_copy,
            cloudsync_on=cloudsync_on,
            policy_configured=policy_configured,
        )
        cloud_transfer = cloud_transfers.get(track.stable_id)
        offload_row = offloads.get(track.stable_id)
        spotify_pending = str(track.stable_id).startswith("spotify-pending:")
        if streaming or spotify_pending or bundled_stable_ids is None:
            remote_stem_status = "unknown"
        elif track.stable_id in bundled_stable_ids:
            remote_stem_status = "ready"
        else:
            remote_stem_status = "not-run"
        row_data: dict[str, Any] = {
                "stable_id": track.stable_id,
                # True exactly when this track has rekordbox meta to serve:
                # bulk_rb_meta yields a row only for a stable_id that has BOTH
                # a rekordbox track_vendor_ids mapping AND a live djmdContent
                # row, which are the same two conditions resolve_content
                # checks before it raises VENDOR_MAPPING_NOT_FOUND. False is a
                # real library state (locally imported track, djay-only
                # mapping, deleted rekordbox row). Since #505 rb-meta serves
                # those a 200 local-vendor payload, so this flag no longer
                # predicts a 404 -- it tells the browser the payload would
                # carry nothing the listing row does not already have, so the
                # per-row fetch can be skipped entirely.
                "has_rb_mapping": meta is not None,
                "artwork_available": artwork_available,
                "artwork_status": artwork_status,
                "title": track.title,
                "artist": track.artist,
                "album": track.album,
                "year": track.year,
                "label": track.label,
                "date_added": date_added_day(
                    track.created_at, meta.date_created if meta is not None else None
                ),
                "color_id": effective_color_id(track, meta.color_id if meta is not None else None),
                # LIBUX-13845: the Last Played column, from the one bulk play-log read above.
                "last_played_at": latest_played_at(
                    track.last_played_at,
                    own_plays[track.stable_id].last_played_at
                    if track.stable_id in own_plays
                    else None,
                ),
                "sources": row_sources(
                    stored_sources.get(track.stable_id), has_rb_mapping=meta is not None, file_path=track.file_path
                ),
                # KEY-CELL-01: a key the user typed is not an analysis failure.
                "key_status": "ok" if track.stable_id in key_edits else key_status,
                "key_reason": None if track.stable_id in key_edits else key_reason,
                "source_flags": source_flags.get(track.stable_id, []),
                "loudness_status": loudness_status,
                "loudness_reason": loudness_reason,
                "bpm_status": bpm_status,
                "bpm_reason": bpm_reason,
                **_bpm_analytics_wire(track),
                # KEY-FALLBACK-01 / KEY-GUESS-01: own -> rekordbox / library -> MIK tag -> guess.
                # DECK-KEY-01: the same resolver GET /tracks/{id} serves the deck.
                **key_chain_for_track(
                    track,
                    own_bpm=bpm_value if bpm_value is not None else track.bpm if bpm_status == "ok" else None,
                    has_rb_mapping=meta is not None,
                    mik=mik_by_sid.get(track.stable_id),
                    guess=key_guesses.get(track.stable_id),
                    key_edit=key_edits.get(track.stable_id),
                ),
                # BPM-RESOLVED-01: the tempo /anlz serves the deck when MIK stands in for a weak own fit.
                **deck_resolved_bpm(
                    _bpm_analytics_wire(track),
                    mik_by_sid.get(track.stable_id),
                    own_bpm=bpm_value if bpm_value is not None else track.bpm,
                    stable_id=track.stable_id,
                    has_rb_mapping=meta is not None,
                    state_db_path=effective_state_db,
                ),
                "rating": track.rating,
                "tracklist_hidden": track.tracklist_hidden,
                "energy": energy,
                "energy_source": energy_source,
                "energy_reason": energy_reason,
                "duration_ms": track.duration_ms,
                "genre": genre,
                "genre_source": genre_source,
                "genre_family": None
                if (family := _LIBRARY_WHEEL.simple_genre_family(genre)) is None
                else family[0],
                "genre_family_color": None
                if family is None
                else family[1],
                "tag_genre": tag_genre,
                "genre_reason": genre_reason,
                # GENRE-02: a guess is served only while the track has no genre,
                # tagged OR shown; a tag the precedence hides still suppresses it.
                "genre_guess": (
                    None
                    if (genre or tag_genre or "").strip()
                    else jev_store.genre_guess(jev_doc, track.stable_id)
                ),
                "comments": _editable_text(
                    track, "comments", meta.comment if meta is not None else None
                ),
                "etag": compute_etag(track.stable_id, track.updated_at, track.selection_tag),
                "preview_b64": preview_b64,
                "preview_max": preview_max,
                "file_availability": file_availability,
                "file_exists": file_exists,
                "file_path": folder,
                "is_streaming": streaming,
                # Which service streams it, from the same path. rb-meta (and
                # its folder_path) never reaches a row with no rekordbox
                # mapping, so this is the only place the browser can learn it.
                "streaming_provider": streaming_provider(folder) if streaming else None,
                "is_remote": is_remote_flag,
                "has_remote_copy": has_remote_copy,
                "deck_load_refusal": row_deck_load_refusal,
                "cloud_transfer": (
                    {
                        "direction": cloud_transfer.direction,
                        "bytes_transferred": cloud_transfer.bytes_transferred,
                        "bytes_total": cloud_transfer.bytes_total,
                    }
                    if cloud_transfer is not None
                    else None
                ),
                "offload": offload_row.wire() if offload_row is not None else None,
                # Synthetic unmatched Spotify rows (spotify-pending:{sha1}).
                "spotify_pending": spotify_pending,
                "remote_stem_status": remote_stem_status,
                "quality": quality[track.stable_id],
                "play_count": (meta.play_count if meta is not None else 0)
                + (own_plays[track.stable_id].count if track.stable_id in own_plays else 0),
                "vocals": vocals,
                "stems": stems[track.stable_id] if with_row_assets else None,
                "lyrics": _row_lyrics(track.stable_id, lyric_verdicts, cached_lines),
                **_grid_and_tempo_fields(
                    grid_verdicts.get(track.stable_id),
                    tempo_verdicts.get(track.stable_id),
                    dismissed=track.grid_flag_dismissed,
                    with_curve=with_row_assets,
                ),
                "is_remix": is_remix_title(track.title),
                "is_radio_edit": is_radio_edit_title(track.title),
            }
        proposal = listing_proposals.get(track.stable_id)
        if proposal is not None:
            row_data["enrichment"] = {
                "state": "proposed" if proposal.state == "pending" else "approved",
                "fields": {
                    "proposed_title": proposal.proposed_title,
                    "proposed_artist": proposal.proposed_artist,
                    "tags": list(proposal.tags),
                },
            }
        rows.append(row_data)
    return rows



def _grid_and_tempo_fields(
    grid: grid_quality_store.StoredGridQuality | None,
    tempo: grid_quality_store.StoredTempoStability | None,
    *,
    dismissed: bool,
    with_curve: bool,
) -> dict[str, Any]:
    """`grid_quality` (with its BPM Stability `tempo` block), `analysis_hints`
    and, on rows that carry disk assets, the strip's `tempo_curve` (issue #7879).
    The tempo block reads the stored verdict only; no grid is parsed here."""
    grid_payload = grid_quality_store.row_payload(grid, dismissed=dismissed)
    quality = grid.quality() if grid is not None else None
    grid_message = grid_quality_message(quality) if quality is not None else None
    tempo_block = (
        grid_quality_store.tempo_row_payload(tempo, grid_message) if grid_message is not None else None
    )
    grid_payload["tempo"] = tempo_block
    return {
        "grid_quality": grid_payload,
        "analysis_hints": (
            {"dynamic_tempo": tempo_block["verdict"] != "steady"} if tempo_block is not None else None
        ),
        "tempo_curve": grid_quality_store.tempo_curve_payload(tempo) if with_curve else None,
    }


def _row_disk_assets(
    track: Any,
    meta: Any,
    *,
    row_assets: Mapping[str, Any] | None,
    resolver: AssetResolver,
    local_ids: Callable[[], frozenset[str]],
    local_artwork: Mapping[str, bool | None],
) -> tuple[str | None, int | None, bool | None, str, dict[str, Any]]:
    """A row's preview strip, cover verdict and vocals: (b64, max, available, status, vocals).

    ``row_assets`` None is the library index (LIBM-172): nothing is read off disk and
    the row says so (no strip, cover unresolved, vocals not analyzed).
    """
    if row_assets is None:
        return None, None, None, "unresolved", {"status": "not_analyzed"}
    if meta is not None:
        assets = row_assets[track.stable_id]
        preview_b64, preview_max = row_preview_strip(
            track.stable_id,
            meta,
            resolver=resolver,
            rb_strip=(assets.preview_b64, assets.preview_max),
            local_ids=local_ids,
        )
        return preview_b64, preview_max, assets.artwork_available, assets.artwork_status, assets.pvdi_vocals
    preview_b64, preview_max = row_preview_strip(track.stable_id, None, local_ids=local_ids)
    artwork_available, artwork_status = _local_artwork_facts(local_artwork[track.stable_id])
    return preview_b64, preview_max, artwork_available, artwork_status, {"status": "not_analyzed"}

def row_preview_strip(
    stable_id: str,
    meta: RbRowMeta | None,
    *,
    resolver: AssetResolver | None = None,
    rb_strip: tuple[str | None, int | None] | None = None,
    local_ids: Callable[[], frozenset[str]] | None = None,
) -> tuple[str | None, int | None]:
    """One listing row's ``(preview_b64, preview_max)`` strip.

    A rekordbox-mapped row reads its strip out of the ANLZ files first
    (``rb_strip`` when the caller already holds it from the batched
    share-root read, LIBM-137; otherwise read here). When there is no
    mapping (issue #735), or the mapping carries no ANLZ preview (issue
    #4510: the /anlz route decodes such a row locally), the row falls back
    to the strip WE decoded, so a row whose only waveform is the local
    decode renders it in the listing instead of a dash until it is selected.
    Cache-read-only on purpose: hydrating 200 rows must never fan out 200
    ffmpeg processes, so the decode stays on the single-track /anlz path and
    a row before that decode shows the honest dash. Neither source yields
    ``(None, None)``, never an invented strip. A page passes ``local_ids``
    (one cache-directory scan for the whole page) so a row with no sidecar
    opens nothing (LIBM-137 warm-page open budget).
    """
    if meta is not None:
        if rb_strip is None:
            rb_strip = preview_strip(meta.analysis_data_path, resolver=resolver)
        if rb_strip[0] is not None:
            return rb_strip
    if local_ids is not None and stable_id not in local_ids():
        return None, None
    return local_preview_strip(stable_id)


def _lane_ok(track: Any, lane: str) -> bool:
    field = track.provenance.get(lane)
    return field is not None and field.status == "ok"


def key_bpm_chain(
    *,
    own_key: str | None,
    own_key_from_lane: bool,
    own_bpm: float | None,
    has_rb_mapping: bool,
    mik: MikTagValues | None,
    guess: tuple[str, float] | None,
    key_edit: str | None = None,
) -> dict[str, Any]:
    """The shown key and BPM with where each came from (KEY-FALLBACK-01).

    Order: the user's own edit (KEY-10229, ``key_source`` "edit"), then our analysis, then the library's own value (rekordbox when the track
    is mapped, else the file's tags), then Mixed In Key's GEOB tag, then, for the
    key only, our best guess, which is served apart (``key_guess``) and never as
    ``key``. ``bpm_source`` is only set here when the MIK tag supplied the BPM;
    otherwise the lane provenance (``_bpm_analytics_wire``) stands.
    """
    out: dict[str, Any] = {"key": own_key, "bpm": own_bpm, "key_guess": None, "key_guess_confidence": None}
    if key_edit is not None:
        out["key"], out["key_source"] = key_edit, "edit"
    elif own_key is not None:
        out["key_source"] = "own" if own_key_from_lane else "rekordbox" if has_rb_mapping else "file_tag"
    elif mik is not None and mik.key is not None:
        out["key"], out["key_source"] = mik.key, "mik_tag"
    elif guess is not None:
        out["key_guess"], out["key_guess_confidence"] = guess
        out["key_source"] = "guess"
    else:
        out["key_source"] = None
    if own_bpm is None and mik is not None and mik.bpm is not None:
        out["bpm"], out["bpm_source"], out["bpm_method"] = mik.bpm, "mik_tag", "from Mixed In Key tag"
    return out


#: DECK-KEY-01: the key fields a track serves on every surface (library row, deck, agents).
KEY_WIRE_FIELDS: tuple[str, ...] = ("key", "key_source", "key_guess", "key_guess_confidence")


def key_chain_for_track(
    track: Any,
    *,
    has_rb_mapping: bool,
    mik: MikTagValues | None,
    guess: tuple[str, float] | None,
    own_bpm: float | None = None,
    key_edit: str | None = None,
) -> dict[str, Any]:
    """DECK-KEY-01: the one key resolver for a track, used by the library row and ``GET /tracks/{id}``.

    The deck loads through ``GET /tracks/{id}``, so a second resolver there let
    the deck and the row disagree. Our key is the key lane's value (an
    ``available-not-selected`` lane included), else the track's own key when the
    lane reports nothing; a guess only stands in for a key lane that declined
    (``failed``). ``own_bpm`` only feeds the row's BPM half of the chain.
    """
    key_value, key_status, _ = _lane_or_track_value(track, "key", track.key)
    field = track.provenance.get("key")
    if field is not None and field.source == "user":
        key_edit = str(field.value)
    return key_bpm_chain(
        own_key=key_value if key_value is not None else track.key if key_status == "ok" else None,
        own_key_from_lane=_lane_ok(track, "key"),
        own_bpm=own_bpm,
        has_rb_mapping=has_rb_mapping,
        mik=mik,
        guess=guess if key_status == "failed" else None,
        key_edit=key_edit,
    )


def load_key_edits(state_db_path: Path | None, stable_ids: Sequence[str]) -> dict[str, str]:
    """KEY-10229: the stored key edits for these tracks; empty when there is no state DB."""
    conn = state_conn_ro(state_db_path)
    if conn is None:
        return {}
    try:
        return key_edit.read_many(conn, stable_ids)
    finally:
        conn.close()


#: BPM-RESOLVED-01: the row's ``bpm_source`` / hover when MIK's tempo stands in for ours.
MIK_RESOLVED_BPM_SOURCE = "mik_beatgrid"
MIK_RESOLVED_BPM_METHOD = "BPM from Mixed In Key (our analysis was low-confidence)"


MIK_PICKED_BPM_METHOD = "BPM from Mixed In Key (you chose it over our analysis)"


def own_grid_tempo_pick(state_db_path: Path, stable_id: str, *, has_rb_mapping: bool) -> tuple[bool, TempoPick | None]:
    """(``/anlz`` serves this track's own grid unedited, the user's stored tempo pick).

    The same reads `served_anlz_payload` makes: which lane serves the grid
    (STANDALONE-06: own for an unmapped track, else the PARITY-02 selection),
    whether an edit is stored (an edited grid is served as edited, so MIK never
    stands in for it) and the GRID-OCTAVE-02 pick. Read only for the few rows
    MIK may resolve.
    """
    # No state.db yet: the documented defaults, read from an empty database.
    target = f"file:{state_db_path}?mode=ro" if state_db_path.exists() else ":memory:"
    conn = sqlite3.connect(target, uri=True)
    try:
        source, _implicit = selection.effective_source_and_implicit_own_for_track(
            conn, "beatgrid", has_rb_mapping=has_rb_mapping
        )
        if source != "own":
            return False, None
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='track_fields'").fetchone():
            return True, None
        if not grid_edit.read(conn, stable_id).for_source("own").is_identity():
            return False, None
        return True, tempo_pick.read(conn, stable_id)
    finally:
        conn.close()


def deck_resolved_bpm(
    bpm_wire: Mapping[str, Any],
    mik: MikTagValues | None,
    *,
    own_bpm: float | None,
    stable_id: str,
    has_rb_mapping: bool,
    state_db_path: Path,
) -> dict[str, Any]:
    """The row overrides that make the listed BPM the tempo `/anlz` serves the deck (BPM-RESOLVED-01).

    Only our own beatgrid's BPM moves, by the rule `/anlz` applies
    (`mik_grid.rule_tempo`, GRID-OCTAVE-01/02): MIK's tempo is listed where it
    is within `mik_grid.MIK_TEMPO_SWAP_MAX` of a low-confidence own fit, or the
    user picked it over ours; the own lane must serve the grid with no stored
    grid edit. Where the tempos disagree (an octave, or over 6%) the row also
    carries ``bpm_disputed`` (until the user picks), ``bpm_alternatives``
    (``[{source, bpm}]``, ours first) and ``bpm_pick``; a far, non-octave
    disagreement also says so in ``bpm_method`` (the BPM hover). Rekordbox and
    user-typed BPMs never reach here. The kick refinement (``grid-phase.json``)
    only slides the lines, so it never changes the tempo. Empty when nothing changes.
    """
    source = bpm_wire.get("bpm_source")
    if not (isinstance(source, str) and source.startswith("own_beatgrid")):
        return {}
    if mik is None or mik.bpm is None or "bpm_confidence_error" in bpm_wire:
        return {}
    confidence = bpm_wire.get("bpm_confidence")
    if mik_grid.compare_tempo(own_bpm, mik.bpm) == "near" and not mik_grid.own_confidence_is_low(confidence):
        return {}
    serves_own, pick = own_grid_tempo_pick(state_db_path, stable_id, has_rb_mapping=has_rb_mapping)
    if not serves_own:
        return {}
    ruling = mik_grid.rule_tempo(own_bpm, mik.bpm, own_confidence=confidence, pick=pick)
    out: dict[str, Any] = {}
    if ruling.alternatives:
        out = {
            "bpm_disputed": ruling.disputed,
            "bpm_alternatives": [{"source": s, "bpm": b} for s, b in ruling.alternatives],
            "bpm_pick": pick,
        }
    if ruling.serve_mik_tempo:
        method = MIK_RESOLVED_BPM_METHOD if ruling.verdict == "near" else MIK_PICKED_BPM_METHOD
        return {**out, "bpm": mik.bpm, "bpm_source": MIK_RESOLVED_BPM_SOURCE, "bpm_method": method}
    if ruling.verdict == "disputed" and ruling.disputed:
        assert own_bpm is not None
        own_method = bpm_wire.get("bpm_method")
        reason = mik_grid.dispute_reason(own_bpm, mik.bpm)
        out["bpm_method"] = f"{own_method}; {reason}" if own_method else reason
    return out


def _lane_or_track_value(
    track: Any, lane: str, track_value: Any
) -> tuple[Any, str, str | None]:
    """A scalar lane's display triple, falling back to the track's own value.

    A lane the state layer reports missing still shows the value the track row
    carries (rekordbox or tag import), as ``ok`` with no reason.
    """
    value, status, reason = _scalar_lane_display(track, lane)
    if status == "missing" and track_value is not None:
        return track_value, "ok", None
    return value, status, reason


def _page_local_ids() -> Callable[[], frozenset[str]]:
    """Scan the local strip cache at most once, and only if a row needs it."""
    memo: list[frozenset[str]] = []

    def ids() -> frozenset[str]:
        if not memo:
            memo.append(local_strip_ids())
        return memo[0]

    return ids


@dataclass(frozen=True)
class PreviewStrips:
    """Strips for a batch of rows, read exactly as a listing row reads them."""

    strips: dict[str, tuple[str, int] | None]
    unmapped: frozenset[str]


def bulk_preview_strips(stable_ids: Sequence[str]) -> PreviewStrips:
    """Each row's Preview strip, from the same reads ``build_track_rows`` makes.

    Same precedence as :func:`row_preview_strip`: a rekordbox-mapped row
    reads its ANLZ strip, falling back to the cached strip we decoded when
    the mapping has none; an unmapped row reads the cached strip. NEVER
    decodes: a row with nothing on disk yet is None. ``unmapped`` names the
    rows the ahead-analysis drain can still fill.
    """
    ids = list(dict.fromkeys(stable_ids))
    metas = bulk_rb_meta(ids)
    row_assets = bulk_rb_row_assets(metas, resolver=AssetResolver())
    strips: dict[str, tuple[str, int] | None] = {}
    local_ids = _page_local_ids()
    for sid in ids:
        meta = metas.get(sid)
        if meta is not None:
            assets = row_assets[sid]
            b64, peak = row_preview_strip(
                sid, meta, rb_strip=(assets.preview_b64, assets.preview_max), local_ids=local_ids
            )
        else:
            b64, peak = row_preview_strip(sid, None, local_ids=local_ids)
        strips[sid] = (b64, peak) if b64 is not None and peak is not None else None
    return PreviewStrips(strips=strips, unmapped=frozenset(i for i in ids if i not in metas))


def _artwork_facts(
    meta: RbRowMeta | None,
    stable_id: str,
    *,
    resolver: AssetResolver | None = None,
) -> tuple[bool | None, str]:
    """Return the same artwork verdict the artwork route would serve.

    The listing has already bulk-resolved each record, so deciding this here
    removes the fragile visible-row /rb-meta request gate entirely.

    ``resolver``: see :func:`build_track_rows` (pin ad59ac) -- the same
    per-call memo threaded through every asset-path lookup for one call.
    """
    if meta is None:
        return _local_artwork_facts(local_artwork_available(stable_id))
    return rb_artwork_facts(meta, resolver=resolver)


def _local_artwork_facts(available: bool) -> tuple[bool | None, str]:
    """Wire pair for a row with no rekordbox mapping (see paths)."""
    if available:
        return True, "ok"
    return False, "no_image_path"


__all__ = [
    "GENRE_REASON_NO_FILE_TAG",
    "GENRE_REASON_NO_REKORDBOX_GENRE",
    "GENRE_REASON_TAG_READER_MISSING",
    "PROBE_BUDGET_ROW_HYDRATION",
    "PROBE_BUDGET_TREE_SUMMARY",
    "AvailabilityProbeMode",
    "FileAvailabilityStatus",
    "PathProbeResult",
    "PreviewStrips",
    "ProbeBudget",
    "build_track_rows",
    "bulk_availability",
    "bulk_availability_for_playlist_summary",
    "bulk_availability_status",
    "bulk_file_exists",
    "bulk_file_size",
    "bulk_preview_strips",
    "bulk_probe_paths",
    "bulk_quality",
    "bulk_rb_meta",
    "is_radio_edit_title",
    "is_remix_title",
    "rb_meta_from_state",
]
