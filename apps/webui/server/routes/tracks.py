"""Tracks endpoints (list / get / patch) -- CAT-05."""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import os
import re
import sqlite3
import stat
import threading
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from apps.analysis_key import key_guess
from apps.analysis_key.canon import canonical_key_text
from apps.cloud import stem_index
from apps.lyrics import cache as lyrics_cache
from apps.lyrics.asr_hallucination import servable_lyrics
from apps.shared import audio_quality, listing_contention, startup_timeline
from apps.shared.events import publish
from apps.shared.mik_tags import MikTagValues
from apps.shared.non_music import is_non_music
from apps.shared.paths import STATE_DB
from apps.shared.state import db as state_db
from apps.shared.state import deleted_tracks, library_edits
from apps.shared.state.writer import StateWriter
from apps.shared.state.writer_tracks import (
    TrackAlreadyRemovedError,
    TrackLifecycleResult,
    TrackNotFoundError,
    TrackNotRemovedError,
)
from apps.stems.artifacts import DEFAULT_STEMS_DIR, bulk_stem_summaries

from .. import boot_grace, mik_tag_cache, rb_vendor
from ..backend import BatchConflictError, ConflictError, StateBackend, Track, TrackFilter, normalize_mytag_name
from ..deps import get_library_data_dir, get_library_state_db, get_read_state, get_write_state
from ..errors import precondition_required
from ..etag import compute_etag
from ..models import (
    LyricsUnavailableOut,
    QualityRungOut,
    TrackIndexItemOut,
    TrackIndexOut,
    TrackListItemOut,
    TrackLoudnessOut,
    TrackLyricsOut,
    TrackOut,
    TrackPatch,
    TrackPlaylistOut,
    TracksPage,
)
from ..mytag_comment_sync import sync_mytag_comments
from ..rb_vendor_pkg.track_rows import KEY_WIRE_FIELDS, _artwork_facts, key_chain_for_track, load_key_edits
from ..reveal_path import RevealPathError, reveal_track_path
from ..shell_output_health import data_dir_from_state_db
from ..track_loudness import track_loudness
from .ingest_job import valid_lyrics_ids
from .rb_hot_cues import HotCueSlotOut, list_hot_cue_slots

router = APIRouter(prefix="/tracks", tags=["tracks"])
MOUNT_UNDER_API_PREFIX = True

# FR-1 item 5 (agent parity for the UI "Hide broken links" toggle). Any
# other value is a 422 straight from FastAPI's Literal validation.
AvailableFilter = Literal["all", "true", "false"]


def keep_by_availability(available: AvailableFilter, file_exists: bool | None) -> bool:
    """True when a row passes the ?available filter (explicit three-state)."""
    if available == "all":
        return True
    if file_exists is None:
        return False
    if available == "true":
        return file_exists
    if available == "false":
        return not file_exists
    raise AssertionError(f"unhandled available filter: {available}")


def _has_rb_mapping(stable_id: str) -> bool:
    """Same criteria build_track_rows uses: a live vendor mapping AND a live
    djmdContent row (rb_vendor.bulk_rb_meta yields a row only for both)."""
    return stable_id in rb_vendor.bulk_rb_meta([stable_id])


def _rb_mapping_and_artwork(stable_id: str) -> tuple[bool, bool | None]:
    """One bulk_rb_meta for both has_rb_mapping and listing's artwork facts."""
    meta_map = rb_vendor.bulk_rb_meta([stable_id])
    artwork_available, _status = _artwork_facts(meta_map.get(stable_id), stable_id)
    return stable_id in meta_map, artwork_available


def _data_dir_from_state_db(state_db_path: Path) -> Path:
    return data_dir_from_state_db(state_db_path)


def _analysis_db_path(request: Request) -> Path:
    override: Path | None = getattr(request.app.state, "analysis_db_path", None)
    return Path(override) if override is not None else STATE_DB


def _stems_dir(request: Request) -> Path:
    configured = getattr(request.app.state, "stems_dir", DEFAULT_STEMS_DIR)
    return Path(configured)


def _lyrics_available(cache_directory: str, stable_id: str) -> bool:
    """True when ``<stable_id>.json`` is a plain file directly inside the cache.

    One ``lstat`` by name, so (decisions, LIBM-137 round 4):

    * letter case follows the volume, exactly as the lyrics read's own lookup
      of the same name does, so the flag and the read cannot disagree;
    * a symlinked entry is "no lyrics", wherever it points: the flag never
      vouches for a file it did not look at;
    * an id that is not one file name (empty, a path separator, a NUL, a
      character no file name can hold) is "no lyrics" and reaches nothing;
    * any error (the cache path is a file, the directory is unreadable, the
      volume went away) is "no lyrics" for that id, never a failed page;
    * an ASR entry that is only Whisper hallucinations (LYRICS-12) is "no
      lyrics", so the flag and ``GET /{stable_id}/lyrics`` agree.
    """
    if not stable_id or "/" in stable_id or os.sep in stable_id:
        return False
    path = os.path.join(cache_directory, f"{stable_id}.json")
    try:
        entry = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISREG(entry.st_mode) and not _is_hallucination_only(path, entry)


#: path -> (mtime_ns, size, hallucination_only). Cache entries are written by
#: atomic replace, so an unchanged (mtime, size) means an unchanged verdict and
#: a page of rows pays one ``lstat`` each after the first read of a file.
_HALLUCINATION_MEMO: dict[str, tuple[int, int, bool]] = {}


def _is_hallucination_only(path: str, entry: os.stat_result) -> bool:
    """LYRICS-12: the entry is an ASR transcript the read route answers 404 for.

    A corrupt entry is left to the lyrics read to report (False here), so this
    flag only ever narrows what the lstat said.
    """
    memo = _HALLUCINATION_MEMO.get(path)
    if memo is not None and memo[0] == entry.st_mtime_ns and memo[1] == entry.st_size:
        return memo[2]
    try:
        lyrics = lyrics_cache.load(Path(path))
    except (OSError, TypeError, ValueError):
        lyrics = None
    verdict = lyrics is not None and servable_lyrics(lyrics) is None
    _HALLUCINATION_MEMO[path] = (entry.st_mtime_ns, entry.st_size, verdict)
    return verdict


def _lyrics_available_bulk(data_dir: Path, stable_ids: list[str]) -> dict[str, bool]:
    """Which ids have a lyrics-cache file: one ``lstat`` per id, no directory read.

    Before LIBM-137 this resolved the cache directory and the entry path once
    per id (two ``Path.resolve()`` walks each, 43 ms per 500 rows). The cost
    is per id asked about, never per entry in the cache, so the one-track
    routes pay for one name.
    """
    cache_directory = str(lyrics_cache.cache_dir(data_dir))
    return {sid: _lyrics_available(cache_directory, sid) for sid in stable_ids}


def _auto_cues_available_bulk(
    analysis_db_path: Path, stable_ids: list[str]
) -> dict[str, bool]:
    if not stable_ids:
        return {}
    available = {sid: False for sid in stable_ids}
    if not analysis_db_path.exists():
        return available
    placeholders = ",".join("?" * len(stable_ids))
    sql = (
        f"SELECT DISTINCT stable_id FROM analysis WHERE stable_id IN ({placeholders})"
        " AND backend NOT LIKE 'own\\_%' ESCAPE '\\'"
    )
    conn = sqlite3.connect(f"file:{analysis_db_path}?mode=ro", uri=True)
    try:
        conn.execute("PRAGMA query_only = ON")
        try:
            for (sid,) in conn.execute(sql, stable_ids):
                available[str(sid)] = True
        except sqlite3.OperationalError as exc:
            if "no such table: analysis" not in str(exc):
                raise
    finally:
        conn.close()
    return available


def _stems_available_from_summary(stems: dict[str, Any]) -> bool:
    # Skip GET /stems only when summary is "none" (404). "invalid" still probes (422).
    return (stems or {}).get("status") != "none"


_STEM_INDEX_CACHE_LOCK = threading.Lock()
_STEM_INDEX_CACHE: dict[Path, tuple[float | None, stem_index.StemAssetIndex]] = {}


def _cached_stem_index(data_dir: Path) -> stem_index.StemAssetIndex:
    """Load the local R2 stem index cache, re-parsing only when its mtime
    changes -- a track-listing page's N rows cost one file read, not N."""
    path = stem_index.local_index_cache_path(data_dir)
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        mtime = None
    with _STEM_INDEX_CACHE_LOCK:
        cached = _STEM_INDEX_CACHE.get(data_dir)
        if cached is not None and cached[0] == mtime:
            return cached[1]
    index = stem_index.load_cached_index(data_dir)
    with _STEM_INDEX_CACHE_LOCK:
        _STEM_INDEX_CACHE[data_dir] = (mtime, index)
    return index


def _stems_available(stable_id: str, stems: dict[str, Any], request: Request) -> bool:
    """True from the local summary, OR (when on-demand hydration is wired on
    this app -- ``app_wiring._bind_stem_hydration``) from the cached R2 index,
    so a bundle absent locally but indexed still reports available and the
    frontend's stems probe actually issues the manifest GET that starts
    hydration (see apps/webui/server/routes/stems.py `_enqueue_hydration`)."""
    if _stems_available_from_summary(stems):
        return True
    data_dir = getattr(request.app.state, "stem_hydration_data_dir", None)
    if data_dir is None:
        return False
    return stable_id in _cached_stem_index(Path(data_dir))


def _optional_resource_flags(
    stable_id: str,
    *,
    request: Request,
    data_dir: Path,
    analysis_db_path: Path,
    stems: dict[str, Any],
) -> tuple[bool, bool, bool]:
    lyrics = _lyrics_available_bulk(data_dir, [stable_id])[stable_id]
    auto_cues = _auto_cues_available_bulk(analysis_db_path, [stable_id])[stable_id]
    return lyrics, auto_cues, _stems_available(stable_id, stems, request)


def _track_own_fields(track: Track) -> dict[str, Any]:
    """The ``TrackOut`` fields read off the state track alone, as plain data."""
    return {
        "stable_id": track.stable_id,
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "duration_ms": track.duration_ms,
        "bpm": track.bpm,
        "key": track.key,
        "rating": track.rating,
        "color_id": track.color_id,
        "tags": list(track.tags or []),
        "notes": track.notes,
        "comments": track.comments,
        "year": track.year,
        "label": track.label,
        "last_played_at": track.last_played_at,
        "tempo_pref": track.tempo_pref,
        "tracklist_hidden": track.tracklist_hidden,
        "file_path": track.file_path,
        "created_at": track.created_at,
        "updated_at": track.updated_at,
        "provenance": {
            k: {
                "value": v.value,
                "source": v.source,
                "confidence": v.confidence,
                "modified_at": v.modified_at,
                "status": v.status,
                "reason": v.reason,
            }
            for k, v in (track.provenance or {}).items()
        },
    }


def _track_fields(
    track: Track,
    has_rb_mapping: bool,
    *,
    lyrics_available: bool,
    auto_cues_available: bool,
    stems_available: bool,
    artwork_available: bool | None,
) -> dict[str, Any]:
    """The ``TrackOut`` fields as plain data, validated once by whoever builds
    the response model (one track here)."""
    return {
        **_track_own_fields(track),
        "has_rb_mapping": has_rb_mapping,
        "lyrics_available": lyrics_available,
        "auto_cues_available": auto_cues_available,
        "stems_available": stems_available,
        "artwork_available": artwork_available,
    }


def _listing_row_from_builder(track: Track, row: dict[str, Any]) -> dict[str, Any]:
    """One listing row as plain data: the state track plus its ``build_track_rows`` row.

    The ONE place a builder field becomes a listing field (issue #5987). ``GET /tracks``
    (``_listing_items``) and ``GET /tracks/index`` (``_index_rows``) read their rows
    here, so a status field cannot be served by one and dropped by the other. The
    golden probe keeps a separate oracle, so a wrong mapping here still fails the
    byte comparison. The index keeps the subset ``TrackIndexItemOut`` serializes.

    Carries every ``TrackListItemOut`` field except the three optional-resource flags
    (``lyrics_available``, ``auto_cues_available``, ``stems_available``), which come
    from reads outside the builder and only the listing pays for.
    """
    return {
        **_track_own_fields(track),
        # Lane values and their display triples come from build_track_rows
        # (STANDALONE-03), not from the state track: the browser treats an
        # absent status as "ok".
        "bpm": row["bpm"],
        "key": row["key"],
        "has_rb_mapping": row["has_rb_mapping"],
        "artwork_available": row["artwork_available"],
        # The vendor row's count (rekordbox plays plus Open DJ plays, PLAYS-01).
        "play_count": int(row["play_count"]),
        "preview_b64": row["preview_b64"],
        "preview_max": row["preview_max"],
        "date_added": row["date_added"],
        # LIBUX-16794: the Source column, on the listing and the index alike.
        "sources": row["sources"],
        # Issue #9737: the Open DJ colour edit, else the rekordbox ColorID.
        "color_id": row["color_id"],
        # LIBUX-13845: play-log aware, so a recorded play shows on the next list read.
        "last_played_at": row["last_played_at"],
        "file_availability": row["file_availability"],
        "file_exists": row["file_exists"],
        "is_remote": bool(row["is_remote"]),
        "is_streaming": row["is_streaming"],
        "streaming_provider": row["streaming_provider"],
        "has_remote_copy": bool(row["has_remote_copy"]),
        "remote_stem_status": row["remote_stem_status"],
        "deck_load_refusal": row["deck_load_refusal"],
        "cloud_transfer": row["cloud_transfer"],
        "offload": row["offload"],
        "quality": row["quality"],
        "vocals": row["vocals"],
        "stems": row["stems"],
        "artwork_status": row["artwork_status"],
        "energy": row["energy"],
        "energy_source": row["energy_source"],
        "energy_reason": row["energy_reason"],
        "key_status": row["key_status"],
        "key_reason": row["key_reason"],
        "source_flags": row["source_flags"],
        "key_guess": row["key_guess"],
        "key_guess_confidence": row["key_guess_confidence"],
        "key_source": row["key_source"],
        "bpm_status": row["bpm_status"],
        "bpm_reason": row["bpm_reason"],
        # The four bpm provenance keys are the only optional builder keys:
        # _bpm_analytics_wire adds them only when the track has bpm provenance
        # or a stored confidence, so an absent one is a real "none". Every other
        # field is read by key, so a builder that stops emitting one fails here
        # instead of serving a fabricated 0, False or null (Sol P1 on #6019).
        "bpm_source": row.get("bpm_source"),
        "bpm_method": row.get("bpm_method"),
        "bpm_confidence": row.get("bpm_confidence"),
        "bpm_confidence_error": row.get("bpm_confidence_error"),
        # GRID-OCTAVE-02: only rows whose tempo disagrees with Mixed In Key carry these.
        "bpm_disputed": row.get("bpm_disputed", False),
        "bpm_alternatives": row.get("bpm_alternatives", []),
        "bpm_pick": row.get("bpm_pick"),
        "loudness_status": row["loudness_status"],
        "loudness_reason": row["loudness_reason"],
        # AGENT-31: the loudness block is served by the single-track read only.
        "loudness": None,
        "lyrics": row["lyrics"],
        "grid_quality": row["grid_quality"],
        "analysis_hints": row["analysis_hints"],
        "is_remix": bool(row["is_remix"]),
        "is_radio_edit": bool(row["is_radio_edit"]),
        "genre": row["genre"],
        "genre_source": row["genre_source"],
        "genre_family": row["genre_family"],
        "genre_family_color": row["genre_family_color"],
        "genre_reason": row["genre_reason"],
        "genre_guess": row["genre_guess"],
        # CMDK-04: the index carries the comment the library shows. Listing
        # models ignore this extra key, while the shared row still owns the
        # builder-to-wire mapping.
        "comments": row["comments"],
        # Source rows carry the complete edit shape so INDEX_ROW_FIELDS can
        # always slice before or after the virtual-row overlay without KeyError.
        "edit_id": None,
        "in_ms": None,
        "out_ms": None,
        "fx": None,
        "edit_label": None,
        "created_by": None,
        "is_edit": False,
        "valid": True,
        "enrichment": row.get("enrichment"),
    }


def _edits_by_source(request: Request) -> dict[str, list[dict[str, Any]]]:
    path = Path(request.app.state.state_db_path)
    if not path.is_file():
        return {}
    conn = state_db.open_ro(path)
    try:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'track_edit'"
        ).fetchone() is None:
            return {}
        rows = library_edits.list_edits(conn)
    finally:
        conn.close()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for edit in rows:
        grouped.setdefault(str(edit["source_track_id"]), []).append(edit)
    return grouped


def _edit_listing_row(source: dict[str, Any], edit: dict[str, Any]) -> dict[str, Any]:
    """Overlay edit identity/window while preserving all source file truth."""
    return {
        **source,
        "edit_id": edit["id"],
        "in_ms": edit["in_ms"],
        "out_ms": edit["out_ms"],
        "fx": edit["fx"],
        "edit_label": edit["label"],
        "created_by": edit["created_by"],
        "is_edit": True,
        "valid": edit["valid"],
    }


#: The fields an index row serializes: every ``TrackIndexItemOut`` field it does not
#: exclude (LIBM-172). ``_index_rows`` keeps exactly these of a listing row.
INDEX_ROW_FIELDS: tuple[str, ...] = tuple(
    name for name, field in TrackIndexItemOut.model_fields.items() if not field.exclude
)


def _track_to_out(
    track: Track,
    has_rb_mapping: bool,
    *,
    lyrics_available: bool,
    auto_cues_available: bool,
    stems_available: bool,
    artwork_available: bool | None,
) -> TrackOut:
    return TrackOut(
        **_track_fields(
            track,
            has_rb_mapping,
            lyrics_available=lyrics_available,
            auto_cues_available=auto_cues_available,
            stems_available=stems_available,
            artwork_available=artwork_available,
        )
    )


#: LIBM-178: the listings hide rekordbox Sampler content unless asked; nothing is deleted.
INCLUDE_NON_MUSIC_DOC = (
    "When true, include non-music rows (rekordbox Sampler files and sample genres, "
    "apps.shared.non_music). Default hides them and counts them in non_music_hidden."
)


#: Issue #9738: the BPM column funnel range, inclusive at both ends.
BPM_MIN_DOC = "Inclusive lower BPM bound; rows with no BPM are left out when a bound is set"
BPM_MAX_DOC = "Inclusive upper BPM bound; a bpm_min above bpm_max is a 422"


def check_bpm_range(bpm_min: float | None, bpm_max: float | None) -> None:
    """Refuse a BPM range whose min is above its max (422 ``bpm_range_invalid``)."""
    if bpm_min is not None and bpm_max is not None and bpm_min > bpm_max:
        raise HTTPException(
            status_code=422,
            detail={"code": "bpm_range_invalid", "message": "bpm_min must not be above bpm_max"},
        )


def keep_by_bpm(bpm_min: float | None, bpm_max: float | None, bpm: float | None) -> bool:
    """True when a row's served BPM is inside the inclusive range (no bound: every row)."""
    if bpm_min is None and bpm_max is None:
        return True
    if bpm is None:
        return False
    return (bpm_min is None or bpm >= bpm_min) and (bpm_max is None or bpm <= bpm_max)


_CAMELOT_KEY = re.compile(r"(?:[1-9]|1[0-2])[AB]")
KEY_QUERY_DOC = "Repeatable key (any notation: 8A, Am, 1m); a row matches any; an unknown key is a 422"


def parse_key_query(key: list[str] | None) -> tuple[str, ...]:
    """Issue #9739: the Key funnel picks as canonical Camelot keys; a key in no notation is a 422 ``key_invalid``."""
    keys: list[str] = []
    for raw in key or []:
        canonical = canonical_key_text(raw.strip())
        if canonical is None or not _CAMELOT_KEY.fullmatch(canonical):
            raise HTTPException(
                status_code=422,
                detail={"code": "key_invalid", "message": f"key {raw!r} is not a musical key in any notation"},
            )
        keys.append(canonical)
    return tuple(dict.fromkeys(keys))


def keep_by_key(keys: tuple[str, ...], key: str | None) -> bool:
    """True when a row's served (canonical) key is one of the picks (no picks: every row)."""
    return not keys or key in keys


GENRE_QUERY_DOC = "Repeatable genre, case-insensitive exact match on the served genre; a row matches any; blank is 422"
RATING_MIN_DOC = "Minimum star rating, 1 to 5; unrated rows drop out"


def parse_genre_query(genre: list[str] | None) -> tuple[str, ...]:
    """Issue #9740: the Genre funnel picks, lower-cased; a blank genre is a 422 ``genre_invalid``."""
    genres: list[str] = []
    for raw in genre or []:
        picked = raw.strip().lower()
        if not picked:
            raise HTTPException(
                status_code=422,
                detail={"code": "genre_invalid", "message": "genre must not be blank"},
            )
        genres.append(picked)
    return tuple(dict.fromkeys(genres))


def keep_by_genre(genres: tuple[str, ...], genre: str | None) -> bool:
    """True when a row's served genre is one of the picks, ignoring case (no picks: every row)."""
    return not genres or (genre or "").strip().lower() in genres


def keep_by_rating(rating_min: int | None, rating: int | None) -> bool:
    """True when a row has at least ``rating_min`` stars (no minimum: every row, unrated rows drop out)."""
    return rating_min is None or (rating is not None and rating >= rating_min)


MYTAG_QUERY_DOC = "Repeatable My Tag name (matched like the tag catalog: case and width ignored); blank is a 422"
MYTAG_MODE_DOC = "How several mytag values combine: or keeps a track holding any, and one holding all"


def parse_mytag_query(mytag: list[str] | None) -> tuple[str, ...]:
    """Issue #9742: the My Tag filter picks, normalised; a blank name is a 422 ``mytag_invalid``."""
    names: list[str] = []
    for raw in mytag or []:
        name = normalize_mytag_name(raw)
        if not name:
            raise HTTPException(
                status_code=422,
                detail={"code": "mytag_invalid", "message": "mytag must not be blank"},
            )
        names.append(name)
    return tuple(dict.fromkeys(names))


def _parse_color_id_query(color_id: list[int] | None) -> tuple[int, ...]:
    if not color_id:
        return ()
    for value in color_id:
        if value < 0 or value > 8:
            raise HTTPException(
                status_code=422,
                detail={"code": "color_id_invalid", "message": "color_id must be 0 to 8"},
            )
    return tuple(color_id)


@router.get("", response_model=TracksPage)
def list_tracks(
    request: Request,
    q: str | None = Query(None, description="Substring match on title/artist"),
    bpm_min: float | None = Query(None, ge=0, description=BPM_MIN_DOC),
    bpm_max: float | None = Query(None, ge=0, description=BPM_MAX_DOC),
    key: list[str] | None = Query(None, description=KEY_QUERY_DOC),
    rating_min: int | None = Query(None, ge=1, le=5, description=RATING_MIN_DOC),
    genre: list[str] | None = Query(None, description=GENRE_QUERY_DOC),
    tag: str | None = None,
    mytag: list[str] | None = Query(None, description=MYTAG_QUERY_DOC),
    mytag_mode: Literal["and", "or"] = Query("or", description=MYTAG_MODE_DOC),
    color_id: list[int] | None = Query(None, description="Repeatable rekordbox ColorID 0..8"),
    available: AvailableFilter = Query(  # noqa: B008  # FastAPI DI
        "all",
        description=(
            "Filter rows on file_exists disk truth (FR-1 agent parity). "
            "Applied to the page AFTER cursor pagination, so a page may "
            "return fewer than `limit` rows while next_cursor still "
            "advances over the full track set."
        ),
    ),
    show_deleted: bool = Query(
        False,
        description="When true, include rows with tracks.deleted_at set. Default hides them.",
    ),
    include_non_music: bool = Query(False, description=INCLUDE_NON_MUSIC_DOC),
    cursor: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> Response:
    with listing_contention.scope():
        check_bpm_range(bpm_min, bpm_max)
        genres = parse_genre_query(genre)
        flt = TrackFilter(
            q=q,
            bpm_min=bpm_min,
            bpm_max=bpm_max,
            keys=parse_key_query(key),
            rating_min=rating_min,
            tag=tag,
            mytags=parse_mytag_query(mytag),
            mytag_mode=mytag_mode,
            color_ids=_parse_color_id_query(color_id),
            cursor=cursor,
            limit=limit,
            show_deleted=show_deleted,
        )
        page = backend.list_tracks(flt)
        items, non_music_hidden = _listing_items(
            request, page.items, available, include_non_music, genres
        )
        # The page is validated ONCE, as a whole, and returned already rendered
        # (LIBM-137). Before, each row was built as a TrackOut, dumped, rebuilt as a
        # TrackListItemOut, and then FastAPI validated and encoded the whole page a
        # third time: 290 ms of a 590 ms page of 500 rows. ``response_model`` on the
        # decorator still documents the shape; a returned Response is sent as is.
        page_out = TracksPage.model_validate(
            {"items": items, "next_cursor": page.next_cursor, "non_music_hidden": non_music_hidden}
        )
        return Response(
            content=page_out.model_dump_json(by_alias=True), media_type="application/json"
        )


def _listing_items(
    request: Request,
    tracks: list[Track],
    available: AvailableFilter,
    include_non_music: bool,
    genres: tuple[str, ...] = (),
) -> tuple[list[TrackListItemOut], int]:
    """One listing row per music track, in order, and how many non-music rows were hidden."""
    state_db_path = Path(request.app.state.state_db_path)
    data_dir = _data_dir_from_state_db(state_db_path)
    rows = rb_vendor.build_track_rows(
        tracks,
        jobs_store=getattr(request.app.state, "jobs_store", None),
        data_dir=get_library_data_dir(request),
        state_db_path=state_db_path,
    )
    stable_ids = [t.stable_id for t in tracks]
    lyrics_by_sid = _lyrics_available_bulk(data_dir, stable_ids)
    auto_cues_by_sid = _auto_cues_available_bulk(_analysis_db_path(request), stable_ids)
    items: list[TrackListItemOut] = []
    edits = _edits_by_source(request)
    non_music_hidden = 0
    for track, row in zip(tracks, rows, strict=False):
        if not keep_by_availability(available, row.get("file_exists")):
            continue
        if not include_non_music and is_non_music(track, row.get("tag_genre")):
            non_music_hidden += 1
            continue
        source = {
            **_listing_row_from_builder(track, row),
            "lyrics_available": lyrics_by_sid[track.stable_id],
            "auto_cues_available": auto_cues_by_sid[track.stable_id],
            "stems_available": _stems_available(track.stable_id, row["stems"], request),
        }
        # Issue #9740: the Genre funnel picks match the served genre of each row (an edit has its own).
        listed = [source, *(_edit_listing_row(source, edit) for edit in edits.get(track.stable_id, []))]
        items.extend(TrackListItemOut(**row) for row in listed if keep_by_genre(genres, row["genre"]))
    return items, non_music_hidden


def _index_rows(
    request: Request, tracks: list[Track], include_non_music: bool = True
) -> tuple[list[dict[str, Any]], int]:
    """One library index row per track, in order, as plain data (LIBM-172).

    Only the fields :class:`TrackIndexItemOut` serializes (``INDEX_ROW_FIELDS``), read
    off the same ``_listing_row_from_builder`` a ``GET /tracks`` row is, minus the
    per-row disk reads (``with_row_assets=False``). The
    route validates every row ONCE, in one call, and serializes once: building a
    ``TrackOut``, dumping it and validating a listing row again, per row, was the
    largest pure-Python cost of the index after the disk reads.

    Also returns how many non-music rows were left out (LIBM-178), none when
    ``include_non_music``.
    """
    if not tracks:
        return [], 0
    rows = rb_vendor.build_track_rows(
        tracks,
        jobs_store=getattr(request.app.state, "jobs_store", None),
        data_dir=get_library_data_dir(request),
        state_db_path=get_library_state_db(request),
        with_row_assets=False,
    )
    kept = [
        (track, row)
        for track, row in zip(tracks, rows, strict=True)
        if include_non_music or not is_non_music(track, row.get("tag_genre"))
    ]
    edits = _edits_by_source(request)
    index_rows: list[dict[str, Any]] = []
    for track, row in kept:
        source = _listing_row_from_builder(track, row)
        index_rows.append({name: source[name] for name in INDEX_ROW_FIELDS})
        for edit in edits.get(track.stable_id, []):
            virtual = _edit_listing_row(source, edit)
            index_rows.append({name: virtual[name] for name in INDEX_ROW_FIELDS})
    return index_rows, len(tracks) - len(kept)


#: Tracks read per backend call while the index is assembled (the backend's own cap).
INDEX_READ_PAGE = 1000


def track_index_body(
    request: Request, backend: StateBackend, include_non_music: bool = False
) -> bytes:
    """The ``GET /tracks/index`` JSON body: plain rows, validated and serialized once.

    ``revision`` is read BEFORE the rows. ``TrackIndexOut`` validates the whole list in
    one call and its serializer writes the body, so field order and number formatting
    are the model's (the golden test in tests/webui/test_track_index_body.py holds the
    bytes to the per-row model path this replaced).
    """
    with listing_contention.scope():
        revision = backend.library_revision()
        rows: list[dict[str, Any]] = []
        non_music_hidden = 0
        cursor: str | None = None
        while True:
            page = backend.list_tracks(TrackFilter(cursor=cursor, limit=INDEX_READ_PAGE))
            page_rows, page_hidden = _index_rows(request, page.items, include_non_music)
            rows.extend(page_rows)
            non_music_hidden += page_hidden
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        try:
            index = TrackIndexOut.model_validate(
                {"revision": revision, "items": rows, "non_music_hidden": non_music_hidden}
            )
            return index.model_dump_json(by_alias=True).encode()
        finally:
            # PERF-DRAIN-02 / PERF-BOOT-01: any path that builds the index body (route, golden
            # tests, probes) ends the ahead drain's and the engine's boot grace. Only once the
            # body is serialized, not when the rows are read: validating and dumping 15k rows
            # takes seconds, and background passes released earlier competed with it for the
            # interpreter (PERF-MON16 round 4). ``finally``: a failed build still ends them.
            drain = getattr(request.app.state, "ahead_analysis", None)
            if drain is not None:
                drain.index_served()
            boot_grace.for_app(request.app).end()


# Declared BEFORE /{stable_id} so "index" is not swallowed as an id.
@router.get("/index", response_model=TrackIndexOut, operation_id="get_track_index")
def get_track_index(
    request: Request,
    accept_encoding: str | None = Header(None),
    if_none_match: str | None = Header(None),
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
    include_non_music: bool = Query(False, description=INCLUDE_NON_MUSIC_DOC),
) -> Response:
    """Every library row in ONE response: the browser's local library index (LIBM-171).

    The same rows, in the same order, as walking ``GET /tracks`` to the end, minus
    the fields no library view reads off an index row and the per-row disk reads
    (preview strip, vocals, cover verdict, stems: LIBM-172), which the browser asks
    ``POST /library/row-assets`` for, rows in view only. The browser holds this once
    and resolves All Tracks from it, the way rekordbox, Serato and Traktor hold their
    library in memory. ``revision`` is the library revision read BEFORE the rows, so a
    change made while they were read shows as a newer revision on the next
    ``GET /tracks/revision``. The ETag is a hash of the body: ``If-None-Match`` with it
    answers 304, gzip when accepted.

    Non-music rows (rekordbox Sampler content, LIBM-178) are left out and counted in
    ``non_music_hidden`` unless ``include_non_music=true``. AutoPlay draws its
    candidates from the view the browser resolves off this index, so it never sees one.
    """
    started, started_cpu = time.perf_counter(), time.thread_time()
    # PERF round 13: the launch's index names what else held the interpreter while it was built.
    first = not startup_timeline.reached("index_served")
    with startup_timeline.busy_threads() if first else contextlib.nullcontext() as busy:
        body = track_index_body(request, backend, include_non_music)
    etag = f'"{hashlib.sha1(body, usedforsecurity=False).hexdigest()}"'
    headers = {"ETag": etag, "Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    not_modified = if_none_match == etag
    if first:
        startup_timeline.mark(
            "index_served",
            status=304 if not_modified else 200,
            build_s=f"{time.perf_counter() - started:.1f}",
            cpu_s=f"{time.thread_time() - started_cpu:.1f}",
            mb=f"{len(body) / 1e6:.1f}",
            busy=busy.summary() if busy is not None else "none",
        )
    if not_modified:
        return Response(status_code=304, headers=headers)
    if accept_encoding is not None and "gzip" in accept_encoding:
        body = gzip.compress(body, compresslevel=1)
        headers["Content-Encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


# Declared BEFORE /{stable_id} so "quality-ladder" is not swallowed as an id.
@router.get("/quality-ladder", response_model=list[QualityRungOut])
def get_quality_ladder() -> list[QualityRungOut]:
    """The six venue rungs, so the UI legend is not a second copy of them."""
    return [QualityRungOut(**rung) for rung in audio_quality.ladder()]


class LyricsCachedIdsOut(BaseModel):
    """Stable ids with a valid on-disk lyrics-cache entry."""

    stable_ids: list[str] = Field(default_factory=list)


class TrackMembershipRefOut(BaseModel):
    playlist_id: str
    position: int


class TrackLifecycleOut(BaseModel):
    stable_id: str
    deleted_at: str | None
    memberships: list[TrackMembershipRefOut]


class DeletedTrackOut(BaseModel):
    """One tombstoned track that has not been restored (LIBM-140).

    ``reason`` is ``user`` for Remove from library, which no re-import undoes,
    or ``missing`` for a watched-folder file that vanished, which comes back
    by itself when the file does.
    """

    stable_id: str
    title: str | None
    artists: list[str]
    file_path: str | None
    deleted_at: str
    reason: Literal["user", "missing"]


@router.get(
    "/deleted",
    response_model=list[DeletedTrackOut],
    operation_id="list_deleted_tracks",
)
def list_deleted_tracks(
    request: Request,
    _backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> list[DeletedTrackOut]:
    """Tombstoned tracks and why, newest removal first.

    A track the user removed stays removed across every re-import and sync until it
    is restored with ``POST /tracks/{stable_id}:undelete``; this list is how a
    person or an agent finds the id to restore.
    """
    conn = state_db.open_ro(Path(request.app.state.state_db_path))
    try:
        removed = deleted_tracks.list_deleted(conn)
    finally:
        conn.close()
    return [
        DeletedTrackOut(
            stable_id=track.stable_id,
            title=track.title,
            artists=track.artists,
            file_path=track.file_path,
            deleted_at=track.deleted_at,
            reason=track.reason,
        )
        for track in removed
    ]


class TrackLibraryRevisionOut(BaseModel):
    revision: str


@router.get("/revision", response_model=TrackLibraryRevisionOut)
def get_library_revision(
    backend: StateBackend = Depends(get_read_state),  # noqa: B008
) -> TrackLibraryRevisionOut:
    """Return a cheap revision probe for clients holding library snapshots."""
    return TrackLibraryRevisionOut(revision=backend.library_revision())


@router.get("/lyrics-cached-ids", response_model=LyricsCachedIdsOut)
def get_lyrics_cached_ids(request: Request) -> LyricsCachedIdsOut:
    """List cached lyric timelines so the UI can skip explicit cache-miss reads."""
    state_db_path = Path(request.app.state.state_db_path)
    done, _corrupt = valid_lyrics_ids(lyrics_cache.cache_dir(state_db_path.parent.parent))
    return LyricsCachedIdsOut(stable_ids=sorted(done))


@router.get(
    "/{stable_id}/lyrics",
    response_model=TrackLyricsOut,
    responses={
        404: {
            "model": LyricsUnavailableOut,
            "description": "No cached line-synced lyrics exist for this track.",
        }
    },
)
def get_track_lyrics(stable_id: str, request: Request) -> TrackLyricsOut:
    """Read the real cached line timeline without fetching or inventing lyrics."""
    state_db_path = Path(request.app.state.state_db_path)
    lyrics = lyrics_cache.load(lyrics_cache.cache_path(state_db_path.parent.parent, stable_id))
    if lyrics is None:
        raise HTTPException(status_code=404, detail=f"no cached lyrics for {stable_id!r}")
    if lyrics.stable_id != stable_id:
        raise ValueError(f"lyrics-cache identity mismatch for {stable_id!r}")
    if not lyrics.lines:
        raise ValueError(f"lyrics-cache contains no line-level lyrics for {stable_id!r}")
    servable = servable_lyrics(lyrics)
    if servable is None:
        # LYRICS-12: an ASR transcript of only Whisper hallucinations ("Thank
        # you.", subtitle credits) is an instrumental, not lyrics.
        raise HTTPException(
            status_code=404,
            detail=f"ASR transcript for {stable_id!r} is hallucination only: no lyrics",
        )
    return TrackLyricsOut(
        stable_id=servable.stable_id,
        source=servable.source,
        lines=[{"start_ms": line.start_ms, "text": line.text} for line in servable.lines],
    )


@router.get("/{stable_id}/playlists", response_model=list[TrackPlaylistOut])
def list_track_playlists(
    stable_id: str,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> list[TrackPlaylistOut]:
    """Live playlists that currently hold this track (LIBM-29).

    404 if the stable_id has no tracks row. 200 [] if the track exists
    but has no live memberships. Tombstoned memberships and deleted
    playlists are excluded.
    """
    backend.get_track(stable_id)
    return [
        TrackPlaylistOut(
            playlist_id=hit.playlist_id,
            name=hit.name,
            vendor=hit.vendor,
            positions=list(hit.positions),
        )
        for hit in backend.list_track_playlists(stable_id)
    ]


def _lifecycle_out(result: TrackLifecycleResult) -> TrackLifecycleOut:
    return TrackLifecycleOut(
        stable_id=result.stable_id,
        deleted_at=result.deleted_at,
        memberships=[
            TrackMembershipRefOut(
                playlist_id=membership.playlist_id,
                position=membership.position,
            )
            for membership in result.memberships
        ],
    )


def _run_track_lifecycle(
    request: Request,
    stable_id: str,
    action: str,
) -> TrackLifecycleResult:
    db_path = Path(request.app.state.state_db_path)
    if not db_path.is_file():
        raise HTTPException(
            status_code=503,
            detail={
                "error": "state_db_missing",
                "message": (
                    f"state DB not found at {db_path}; track lifecycle writes "
                    "require an initialised state.db"
                ),
            },
        )
    conn = state_db.open_rw(db_path)
    try:
        with StateWriter(conn, actor="webui") as writer, writer.transaction():
                if action == "remove":
                    result = writer.remove_from_library(stable_id)
                elif action == "undelete":
                    result = writer.undelete_track(stable_id)
                else:
                    raise AssertionError(f"unknown track lifecycle action: {action}")
        return result
    except TrackNotFoundError as exc:
        if conn.in_transaction:
            conn.rollback()
        raise HTTPException(
            status_code=404,
            detail={"error": "not_found", "message": str(exc)},
        ) from exc
    except TrackAlreadyRemovedError as exc:
        if conn.in_transaction:
            conn.rollback()
        raise HTTPException(
            status_code=409,
            detail={"error": "already_removed", "message": str(exc)},
        ) from exc
    except TrackNotRemovedError as exc:
        if conn.in_transaction:
            conn.rollback()
        raise HTTPException(
            status_code=409,
            detail={"error": "not_removed", "message": str(exc)},
        ) from exc
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


@router.post("/{stable_id}:remove", response_model=TrackLifecycleOut)
def remove_track_from_library(
    stable_id: str,
    request: Request,
    _backend: StateBackend = Depends(get_write_state),  # noqa: B008  # FastAPI DI
) -> TrackLifecycleOut:
    """Soft-delete a track from the library while keeping the audio file on disk.

    Uses ``POST :remove`` rather than ``DELETE /tracks/{stable_id}`` so
    ``LIBM-53`` can own file deletion later as a separate, harder action.
    """
    result = _run_track_lifecycle(request, stable_id, "remove")
    publish(
        "library.changed",
        {
            "kind": "tracks",
            "ids": [stable_id],
            "playlist_ids": [m.playlist_id for m in result.memberships],
        },
    )
    return _lifecycle_out(result)


@router.post("/{stable_id}:undelete", response_model=TrackLifecycleOut)
def undelete_track_from_library(
    stable_id: str,
    request: Request,
    _backend: StateBackend = Depends(get_write_state),  # noqa: B008  # FastAPI DI
) -> TrackLifecycleOut:
    """Restore a tombstoned track and the memberships this remove stamped."""
    result = _run_track_lifecycle(request, stable_id, "undelete")
    publish(
        "library.changed",
        {
            "kind": "tracks",
            "ids": [stable_id],
            "playlist_ids": [m.playlist_id for m in result.memberships],
        },
    )
    return _lifecycle_out(result)


class TrackDeckOut(TrackOut):
    """LATENCY-9993: the single-track read, with hot cue slots embedded on request."""

    #: Present only for ``include=hot_cues``: the list ``GET /tracks/{id}/hot-cues`` returns.
    hot_cues: list[HotCueSlotOut] | None = Field(default=None, exclude_if=lambda value: value is None)


TrackInclude = Literal["hot_cues"]


@router.get("/{stable_id}", response_model=TrackDeckOut)
def get_track(
    stable_id: str,
    request: Request,
    response: Response,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
    include: list[TrackInclude] | None = Query(  # noqa: B008  # FastAPI DI
        None, description="Extra blocks to embed. `hot_cues` embeds the GET /tracks/{id}/hot-cues list (LATENCY-9993)."
    ),
) -> TrackDeckOut:
    # NotFoundError -> handle_not_found (errors.py).
    track = backend.get_track(stable_id)
    response.headers["ETag"] = compute_etag(track.stable_id, track.updated_at, track.selection_tag)
    state_db_path = Path(request.app.state.state_db_path)
    data_dir = _data_dir_from_state_db(state_db_path)
    stems = bulk_stem_summaries([stable_id], stems_dir=_stems_dir(request))[stable_id]
    lyrics, auto_cues, stems_avail = _optional_resource_flags(
        stable_id,
        request=request,
        data_dir=data_dir,
        analysis_db_path=_analysis_db_path(request),
        stems=stems,
    )
    has_rb_mapping, artwork_available = _rb_mapping_and_artwork(stable_id)
    out = TrackDeckOut.model_validate(
        _track_to_out(
            track,
            has_rb_mapping=has_rb_mapping,
            lyrics_available=lyrics,
            auto_cues_available=auto_cues,
            stems_available=stems_avail,
            artwork_available=artwork_available,
        ),
        from_attributes=True,
    )
    out.loudness = loudness_block(state_db_path, stable_id)
    if include and "hot_cues" in include:
        out.hot_cues = list_hot_cue_slots(stable_id, request, backend)
    # KEY-FALLBACK-01: Mixed In Key's tag stands in for a missing key or BPM.
    mik = mik_tag_cache.mik_values(state_db_path, {stable_id: track.file_path}, read_missing=True).get(stable_id)
    resolved = deck_key_fields(track, has_rb_mapping=has_rb_mapping, state_db_path=state_db_path, mik=mik)
    for name, value in resolved.items():
        setattr(out, name, value)
    if out.bpm is None and mik is not None and mik.bpm is not None:
        out.bpm = mik.bpm
    return out


def deck_key_fields(
    track: Track, *, has_rb_mapping: bool, state_db_path: Path, mik: MikTagValues | None
) -> dict[str, Any]:
    """DECK-KEY-01: the key the deck loads, resolved exactly as the library row resolves it.

    One resolver (``key_chain_for_track``) for both, so a Mixed In Key or guessed
    key the row shows can never load onto the deck as blank or with another source.
    """
    guess = key_guess.load_key_guesses(
        state_db_path, [track.stable_id], backend=key_guess.KEY_BACKEND, version=key_guess.KEY_VERSION
    ).get(track.stable_id)
    edit = load_key_edits(state_db_path, [track.stable_id]).get(track.stable_id)
    chain = key_chain_for_track(track, has_rb_mapping=has_rb_mapping, mik=mik, guess=guess, key_edit=edit)
    return {name: chain[name] for name in KEY_WIRE_FIELDS}


def loudness_block(state_db_path: Path, stable_id: str) -> TrackLoudnessOut:
    """The track's loudness, or status ``error`` when the store or its row is broken (AGENT-31).

    A missing store or schema, a corrupt row and an unreadable database are all a broken store, not an unmeasured
    track: served as ``error`` with the reason so the rest of the track still reads, and a consumer of loudness (the
    AutoDJ profile) refuses it rather than planning without a trim (Sol P2 #7594)."""
    try:
        return track_loudness(state_db_path, stable_id)
    except (FileNotFoundError, RuntimeError, ValueError, sqlite3.Error) as error:
        return TrackLoudnessOut(lufs=None, status="error", reason=f"{type(error).__name__}: {error}")


@router.post("/{stable_id}:reveal", status_code=204, operation_id="reveal_track")
def reveal_track(
    stable_id: str,
    backend: StateBackend = Depends(get_read_state),  # noqa: B008  # FastAPI DI
) -> Response:
    """Reveal a track's local file in the OS file manager."""
    track = backend.get_track(stable_id)
    try:
        reveal_track_path(track.file_path)
    except RevealPathError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return Response(status_code=204)


def _sync_mytag_comment_block(request: Request, backend: StateBackend, updated: Track, patch_dict: dict) -> Track:
    """Re-render the My Tag comment block after a tag or comment edit (issue #10025); a lost race is a 409."""
    if not {"comments", "tags_add", "tags_remove"} & patch_dict.keys():
        return updated
    try:
        (synced,) = sync_mytag_comments(request.app, backend, [updated], source="webui")
    except BatchConflictError as exc:  # another writer landed between the edit and its block re-render
        raise ConflictError(backend.get_track(updated.stable_id).to_dict(), exc.conflicts[0]["current_etag"]) from exc
    return synced


@router.patch("/{stable_id}", response_model=TrackOut)
def patch_track(
    stable_id: str,
    patch: TrackPatch,
    request: Request,
    response: Response,
    if_match: str | None = Header(None, alias="If-Match"),
    backend: StateBackend = Depends(get_write_state),  # noqa: B008  # FastAPI DI
):
    if not if_match:
        return precondition_required(
            "PATCH /tracks/{stable_id} requires If-Match header"
        )
    patch_dict: dict = {}
    if patch.rating is not None or "rating" in patch.model_fields_set:
        patch_dict["rating"] = patch.rating
    if patch.notes is not None or "notes" in patch.model_fields_set:
        patch_dict["notes"] = patch.notes
    if patch.genre is not None or "genre" in patch.model_fields_set:
        patch_dict["genre"] = patch.genre
    if patch.comments is not None or "comments" in patch.model_fields_set:
        patch_dict["comments"] = patch.comments
    if patch.tags_add is not None:
        patch_dict["tags_add"] = patch.tags_add
    if patch.tags_remove is not None:
        patch_dict["tags_remove"] = patch.tags_remove
    if patch.tempo_pref is not None or "tempo_pref" in patch.model_fields_set:
        # PREF-2163: {} or an all-null object means "no preference", stored as null.
        tempo_pref = patch.tempo_pref.model_dump() if patch.tempo_pref is not None else None
        patch_dict["tempo_pref"] = (
            tempo_pref if tempo_pref and any(v is not None for v in tempo_pref.values()) else None
        )
    if "tracklist_hidden" in patch.model_fields_set:
        patch_dict["tracklist_hidden"] = patch.tracklist_hidden
    if "color_id" in patch.model_fields_set:
        patch_dict["color_id"] = patch.color_id
    try:
        updated = backend.update_track(
            stable_id, patch_dict, expected_etag=if_match, source="webui"
        )
        updated = _sync_mytag_comment_block(request, backend, updated, patch_dict)
    except ConflictError as exc:
        # update_track raises straight from the backend layer (current.to_dict()),
        # bypassing _track_to_out, so the 409 payload never picks up has_rb_mapping
        # on its own; the track page's "Take theirs" reads this field off it (#736
        # review). Same criteria as every other TrackOut response, computed here
        # since only the route layer has _has_rb_mapping.
        exc.current["has_rb_mapping"] = _has_rb_mapping(stable_id)
        raise
    response.headers["ETag"] = compute_etag(
        updated.stable_id, updated.updated_at, updated.selection_tag
    )
    publish("library.changed", {"kind": "tracks", "ids": [updated.stable_id]})
    state_db_path = Path(request.app.state.state_db_path)
    data_dir = _data_dir_from_state_db(state_db_path)
    stems = bulk_stem_summaries([stable_id], stems_dir=_stems_dir(request))[stable_id]
    lyrics, auto_cues, stems_avail = _optional_resource_flags(
        stable_id,
        request=request,
        data_dir=data_dir,
        analysis_db_path=_analysis_db_path(request),
        stems=stems,
    )
    has_rb_mapping, artwork_available = _rb_mapping_and_artwork(stable_id)
    return _track_to_out(
        updated,
        has_rb_mapping=has_rb_mapping,
        lyrics_available=lyrics,
        auto_cues_available=auto_cues,
        stems_available=stems_avail,
        artwork_available=artwork_available,
    )
