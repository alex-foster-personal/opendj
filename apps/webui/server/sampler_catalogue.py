"""Edge sampler slot catalogue: every loop of the library as a grid-snapped slot row.

Spec: ``private-path-redacted`` sections 3.1 (where slots come from) and 3.2 (what a slot carries).
The catalogue joins the own cue store's loops with rekordbox's (``sampler_rekordbox``) and the
captures in ``sampler.db`` (``apps.shared.state.sampler_store``), snaps each
to the track's EXISTING grid through the sources seam (``sampler_sources``), and returns slot rows
in the wire shape. Ranking, filtering and paging are the route's (``sampler_core.rank``,
``sampler_core.matches_query``). Derived grids, peaks and listing rows are cached per process,
keyed by a fingerprint of everything they derive from, so a warm build reads no analysis.

Mini-PRD:
  ✔︎ ✅ 🎯 one slot per loop hot cue and memory loop, own and rekordbox, snapped to the grid
    [if] a loop cue starts 30 ms after a beat [then] its slot's in_ms is that beat [else ⛔️]
    [if] the own store holds hot cue A [then] rekordbox's hot loop A is not listed [else ⛔️]
    [if] own and rekordbox hold the same memory loop [then] it is listed once [else ⛔️]
  ✔︎ ✅ 🎯 a track with no usable grid yields no slot and counts in skipped_no_grid
    [if] a track's grid has no beats [then] it has no slot and skipped_no_grid counts it [else ⛔️]
  ✔︎ ✅ 🎯 the catalogue is cached per (stable_id, track fingerprint): 2,000 slots list fast
    [if] 2,000 slots are listed warm [then] it takes under 300 ms and no track is analysed twice [else ⛔️]
  ✔︎ ✅ 🎯 a slot's stored name, description and settings join from sampler.db; recency is its edit stamp
    [if] a slot was renamed through PATCH [then] a cold build lists it with the new name [else ⛔️]
    [if] a slot has no stored settings [then] it lists the defaults [else ⛔️]
  ✔︎ ✅ 🎯 captures from sampler.db list beside the loops, with their vector; recency is their stamp
    [if] a capture is stored [then] it lists as source capture with its vector [else ⛔️]
    [if] a capture is deleted [then] it no longer lists [else ⛔️]
  ✔︎ ✅ 🎯 a slot carries its cue's rekordbox ColorTableIndex as color_index (own cue store or rekordbox)
    [if] a loop hot cue has colour 5 [then] its slot's color_index is 5, a capture's is None [else ⛔️]
  ✔︎ ✅ 🎯 an unchanged library answers the last built catalogue unbuilt; any change shows on the next listing
    [if] two listings run with nothing changed [then] the second reads no stem manifest and derives no row [else ⛔️]
    [if] a stem-set lands, a loop cue is added or a slot is renamed [then] the next listing shows it [else ⛔️]
    [if] a slot is looked up by id on a warm catalogue [then] nothing is rebuilt [else ⛔️]
  ✔︎ ✅ 🎯 one cold build at a time: concurrent callers wait for it and share its result
    [if] two threads list a cold catalogue at once [then] each track is analysed once [else ⛔️]
    [if] a listing arrives inside the boot grace [then] it builds only once the grace has ended [else ⛔️]
  ✔︎ ✅ 🎯 a launch's first listing answers the last session's catalogue at once, then the real build replaces it
    [if] a catalogue was built in an earlier run [then] the first listing answers it without waiting for the boot grace [else ⛔️]
    [if] the first real build differs from the answer given [then] library.changed kind sampler names the changed ids [else ⛔️]
    [if] a slot is renamed, captured or deleted [then] no listing answers the last session's catalogue again [else ⛔️]
  ? starter slots (S14) and vendor-only cue tracks are later slices
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, ClassVar

from fastapi import Request

from apps.shared.events import publish
from apps.shared.state import cue_store, sampler_store
from apps.shared.state import db as state_db

from . import boot_grace, sampler_rekordbox
from .backend import StateBackend
from .routes.grid_edit import state_db_path
from .sampler_core import (
    LOOP_CUE_COLOR,
    PEAK_POINTS,
    SOURCE_CAPTURE,
    SOURCE_LOOP,
    SOURCE_MEMORY,
    Region,
    TrackAnalysis,
    region_peaks,
    slot_id_of,
    snap_region,
    usable_grid,
)
from .sampler_models import default_settings
from .sampler_rekordbox import RbLoop
from .sampler_sources import SamplerSources, TrackMeta, sources_for

_log = logging.getLogger(__name__)

_CUE_ROWS_SQL = (
    "SELECT f.stable_id, f.value_json FROM track_fields f JOIN tracks t ON t.stable_id = f.stable_id "
    "WHERE f.field_name = ? AND t.deleted_at IS NULL"
)
# One row per call, not one per track: every row stepped releases and retakes the interpreter lock,
# and with busy engine threads each retake waits its turn (15,000 rows cost 8 to 13 s, Mon 16 Nov 2026).
_US, _RS = "\x1f", "\x1e"  # unit and record separators, in no stable_id, stamp or field name
_FINGERPRINT_SQL = (
    "SELECT group_concat(t.stable_id || char(31) || t.updated_at || char(31) || "
    "  coalesce((SELECT group_concat(f.field_name || '@' || f.modified_at, ',') FROM track_fields f "
    "   WHERE f.stable_id = t.stable_id), '') || char(31) || "
    "  coalesce((SELECT a.state || '@' || a.checked_at FROM track_availability a WHERE a.stable_id = t.stable_id), "
    "  'None'), char(30)) "
    "FROM tracks t JOIN json_each(?) j ON j.value = t.stable_id WHERE t.deleted_at IS NULL"
)
# What decides which tracks have loops at all: the own cue rows' stamps and rekordbox's id mapping.
_LISTING_SIGNATURE_SQL = (
    "SELECT (SELECT group_concat(f.stable_id || '@' || f.modified_at, ',') FROM track_fields f "
    "  JOIN tracks t ON t.stable_id = f.stable_id WHERE f.field_name = ? AND t.deleted_at IS NULL), "
    "(SELECT group_concat(v.stable_id || '=' || v.vendor_id, ',') FROM track_vendor_ids v "
    "  JOIN tracks t ON t.stable_id = v.stable_id "
    "  WHERE v.vendor = 'rekordbox' AND v.deleted_at IS NULL AND t.deleted_at IS NULL)"
)


@dataclass(frozen=True)
class _RawRegion:
    source: str
    cue_letter: str | None
    in_ms: float
    out_ms: float
    beats: int | None
    color: int | None  # the cue's rekordbox ColorTableIndex; None for a capture or an uncoloured cue


@dataclass(frozen=True)
class _DerivedSlot:
    raw: _RawRegion
    region: Region
    peaks: dict[str, list[float]]


@dataclass(frozen=True)
class _DerivedTrack:
    has_grid: bool
    slots: tuple[_DerivedSlot, ...]


_RegionsKey = tuple[str | None, tuple[RbLoop, ...]]
_DerivedKey = tuple[str, str, tuple[_RawRegion, ...]]


@dataclass(frozen=True)
class Catalogue:
    """Every slot of the library, the tracks skipped for no grid, and rekordbox's status."""

    slots: list[dict[str, Any]]
    skipped_no_grid: int
    recency: dict[str, str]  # slot_id -> last edit stamp from sampler.db
    rekordbox: str  # "ok" or "unavailable: <reason>"

    @cached_property
    def slot_by_id(self) -> dict[str, dict[str, Any]]:
        """The slots by slot_id, so a lookup on a warm catalogue is one dict read."""
        return {s["slot_id"]: s for s in self.slots}


@dataclass(frozen=True)
class _Built:
    """A built catalogue and the exact inputs it was built from; equal inputs answer it unbuilt."""

    listing_signature: tuple[str | None, str | None]
    rekordbox: sampler_rekordbox.RbLoops
    stored: dict[str, sampler_store.TrackSamplerData]
    fingerprints: dict[str, str]
    stem_stamps: dict[str, Any]
    catalogue: Catalogue


class _Cache:
    """Per-process caches keyed by (stable_id, track fingerprint), and the last built catalogue."""

    derived: ClassVar[dict[_DerivedKey, _DerivedTrack]] = {}
    meta: ClassVar[dict[tuple[str, str], TrackMeta]] = {}
    # cue blob + rekordbox loops -> regions; parsing 250 cue blobs was half of a warm build
    regions: ClassVar[dict[_RegionsKey, tuple[_RawRegion, ...]]] = {}
    stems: ClassVar[dict[tuple[str, Any], tuple[str, ...] | None]] = {}  # (sid, manifest stamp) -> parts
    built: ClassVar[_Built | None] = None
    # One build at a time: a second caller of a cold build waits, then answers the first's result unbuilt.
    lock: ClassVar[threading.Lock] = threading.Lock()
    # The last session's catalogue, answered until this process's first build (PERF-MON16 round 9).
    last_served: ClassVar[Catalogue | None] = None
    last_dropped: ClassVar[bool] = False
    last_saved: ClassVar[Catalogue | None] = None
    revalidation_lock: ClassVar[threading.Lock] = threading.Lock()
    revalidation_started: ClassVar[bool] = False


def reset_caches(*, as_new_process: bool = False) -> None:
    """Forget every cached derivation, the built catalogue and the rekordbox read, so the next build starts cold.

    ``as_new_process`` keeps the last run's catalogue on disk answerable, as a fresh launch finds it.
    """
    _Cache.derived, _Cache.meta, _Cache.regions, _Cache.stems, _Cache.built = {}, {}, {}, {}, None
    _Cache.last_served, _Cache.last_dropped, _Cache.last_saved = None, not as_new_process, None
    _Cache.revalidation_started = False
    sampler_rekordbox.reset_cache()


# ---------- the last session's catalogue -----------------------------------------------
# A cold build is 4 to 5 s alone on a 15,000-track library and 16 to 17 s at launch, where it starts the
# moment the boot grace releases every held scanner (PERF-MON16 round 9, Mon 16 Nov 2026). So each build is
# kept beside state.db, and a launch's listings answer it until this process's own build finishes:
# stale-while-revalidate. The build after the grace (the idle pre-render warm, or any listing) replaces it,
# and when it differs, library.changed kind sampler tells the page to list again.

LAST_FILE_NAME = "sampler-catalogue-last.json"
#: Bump when a slot row's meaning changes; a file of another format is never answered.
LAST_FILE_FORMAT = 1


def last_file(request: Request) -> Path:
    """Where the last built catalogue is kept: beside state.db, in the data dir's state folder."""
    return state_db_path(request).parent / LAST_FILE_NAME


def _read_last(path: Path) -> Catalogue | None:
    """The kept catalogue, or None when there is none or it is another format or row shape."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if raw.get("format") != LAST_FILE_FORMAT:
        return None
    if any(set(slot) != SLOT_ROW_KEYS for slot in raw["slots"]):
        _log.warning("sampler: %s holds slot rows of another shape; building instead", path)
        return None
    return Catalogue(
        slots=raw["slots"], skipped_no_grid=raw["skipped_no_grid"], recency=raw["recency"], rekordbox=raw["rekordbox"]
    )


def _write_last(path: Path, catalogue: Catalogue) -> None:
    """Keep ``catalogue`` for the next launch, replacing the file whole (a crash never leaves half a file)."""
    body = {
        "format": LAST_FILE_FORMAT,
        "slots": catalogue.slots,
        "skipped_no_grid": catalogue.skipped_no_grid,
        "recency": catalogue.recency,
        "rekordbox": catalogue.rekordbox,
    }
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(body, separators=(",", ":")), encoding="utf-8")
    os.replace(temporary, path)


def drop_last_session_catalogue() -> None:
    """A slot was renamed, captured or deleted: from now on every listing builds, never the kept answer."""
    _Cache.last_dropped = True


def _changed_ids(before: Catalogue, after: Catalogue) -> list[str]:
    """Stable ids whose slots differ between two catalogues (added, removed or changed), compared as JSON."""
    old = {s["slot_id"]: json.loads(json.dumps(s)) for s in before.slots}
    new = {s["slot_id"]: json.loads(json.dumps(s)) for s in after.slots}
    return sorted({(old.get(k) or new[k])["stable_id"] for k in old.keys() | new.keys() if old.get(k) != new.get(k)})


def _after_build(request: Request, catalogue: Catalogue) -> None:
    """Keep a newly built catalogue; if the last session's answer was given and differs, say which ids moved."""
    if catalogue is _Cache.last_saved:
        return
    served = _Cache.last_served
    _Cache.last_served = None
    _write_last(last_file(request), catalogue)
    _Cache.last_saved = catalogue
    if served is not None:
        changed = _changed_ids(served, catalogue)
        if changed:
            publish("library.changed", {"kind": "sampler", "ids": changed})


# ---------- regions ------------------------------------------------------------------


def loop_regions(cue_value_json: str | None, rb_loops: Sequence[RbLoop]) -> list[_RawRegion]:
    """The own row's loops, else rekordbox's: cue_store.load()'s rule, where an own row is the whole cue set
    (ingest copied rekordbox's in) and vendor cues are only the fallback for a track with no row, so a loop
    removed in Open DJ never comes back as a slot; memory loops are deduped on the region."""
    if cue_value_json is not None:
        rb_loops = ()
    own_slots: set[str] = set()
    out: list[_RawRegion] = []
    for raw in json.loads(cue_value_json).get("cues", []) if cue_value_json else []:
        cue = cue_store.cue_view(cue_store.normalize_cue(raw))
        if cue["kind"] == "hot_cue":
            own_slots.add(cue["slot"])
        if cue["is_loop"] and cue["kind"] in ("hot_cue", "loop"):
            source = SOURCE_LOOP if cue["kind"] == "hot_cue" else SOURCE_MEMORY
            out.append(_RawRegion(source, cue["slot"], cue["in_ms"], cue["out_ms"], None, cue["color_table_index"]))
    memory = {(r.in_ms, r.out_ms) for r in out if r.source == SOURCE_MEMORY}
    for loop in rb_loops:
        if loop.slot is not None and loop.slot not in own_slots:
            out.append(_RawRegion(SOURCE_LOOP, loop.slot, loop.in_ms, loop.out_ms, None, loop.color))
        elif loop.slot is None and (loop.in_ms, loop.out_ms) not in memory:
            out.append(_RawRegion(SOURCE_MEMORY, None, loop.in_ms, loop.out_ms, None, loop.color))
    return out


def _fingerprints(conn: sqlite3.Connection, sids: set[str]) -> dict[str, str]:
    """Everything a slot's grid, peaks and library row derive from: track row, fields, availability."""
    (packed,) = conn.execute(_FINGERPRINT_SQL, (json.dumps(sorted(sids)),)).fetchone()
    out: dict[str, str] = {}
    for record in packed.split(_RS) if packed else ():
        sid, upd, fields, avail = record.split(_US)
        out[sid] = hashlib.sha1(
            f"{upd}|{','.join(sorted(fields.split(',')))}|{avail}".encode(), usedforsecurity=False
        ).hexdigest()
    return out


def _stem_stamps(sources: SamplerSources, request: Request, sids: Sequence[str]) -> dict[str, Any]:
    return {sid: sources.stem_stamp(request, sid) for sid in sids}


def _stem_parts(sources: SamplerSources, request: Request, sid: str, stamp: Any) -> tuple[str, ...] | None:
    """The track's stem parts, read again only when its manifest's stamp moved (a stem-set landed or changed)."""
    key = (sid, stamp)
    if key not in _Cache.stems:
        _Cache.stems[key] = sources.stem_parts(request, sid)
    return _Cache.stems[key]


def _derive(sources: SamplerSources, request: Request, sid: str, regions: tuple[_RawRegion, ...]) -> _DerivedTrack:
    analysis: TrackAnalysis = sources.analysis(request, sid)
    if not usable_grid(analysis.beats_ms):
        return _DerivedTrack(has_grid=False, slots=())
    slots = []
    for raw in regions:
        region = snap_region(analysis.beats_ms, raw.in_ms, raw.out_ms, raw.beats)
        if region is None:
            _log.warning(
                "sampler: %s %s %s-%s is under a beat or off the grid; no slot", sid, raw.source, raw.in_ms, raw.out_ms
            )
            continue
        try:
            peaks = region_peaks(analysis, region.in_ms, region.out_ms)
        except ValueError as exc:
            # One unreadable waveform must not fail the whole list: the slot still lists and plays,
            # drawn flat, and the reason is logged.
            _log.warning(
                "sampler: %s %s %s-%s has no usable peaks (%s); listed flat",
                sid,
                raw.source,
                region.in_ms,
                region.out_ms,
                exc,
            )
            peaks = dict.fromkeys(analysis.bands, [0.0] * PEAK_POINTS)
        slots.append(_DerivedSlot(raw, region, peaks))
    return _DerivedTrack(has_grid=True, slots=tuple(slots))


def _slot_row(
    slot_id: str,
    sid: str,
    d: _DerivedSlot,
    meta: TrackMeta,
    stem_parts: tuple[str, ...] | None,
    stored: dict[str, Any],
    capture: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "slot_id": slot_id,
        "stable_id": sid,
        "source": d.raw.source,
        "cue_letter": d.raw.cue_letter,
        "in_ms": d.region.in_ms,
        "out_ms": d.region.out_ms,
        "beats": d.region.beats,
        "native_bpm": d.region.native_bpm,
        "key": meta.key,
        "energy": meta.energy,
        "color": LOOP_CUE_COLOR,
        "color_index": d.raw.color,
        "title": meta.title,
        "artist": meta.artist,
        "name": stored.get("name"),
        "description": stored.get("description", ""),
        "vector": stored.get("vector") or (capture["vector"] if capture else None),
        "settings": stored.get("settings") or default_settings(is_loop=True),
        "flags": meta.flags,
        "peaks": d.peaks,
        "stems_ready": stem_parts is not None,
        "stem_parts": list(stem_parts) if stem_parts is not None else None,
    }


#: Every key of a slot row (``_slot_row``), so a kept catalogue of another shape is never answered.
SLOT_ROW_KEYS = frozenset(
    {
        "slot_id",
        "stable_id",
        "source",
        "cue_letter",
        "in_ms",
        "out_ms",
        "beats",
        "native_bpm",
        "key",
        "energy",
        "color",
        "color_index",
        "title",
        "artist",
        "name",
        "description",
        "vector",
        "settings",
        "flags",
        "peaks",
        "stems_ready",
        "stem_parts",
    }
)


# ---------- build --------------------------------------------------------------------


def build_catalogue(request: Request, backend: StateBackend) -> Catalogue:
    """Every grid-snapped slot of the live library, with the tracks skipped for no grid.

    Answers the last built catalogue, unbuilt, when every input it derives from is unchanged: the own
    cue rows' stamps, rekordbox's read and id mapping, sampler.db's rows, each listed track's
    fingerprint and each stem manifest's stamp. Any change rebuilds (no time-based staleness).
    Builds are serialised, so callers arriving during a cold build wait for it instead of building again.
    A build inside the boot grace first waits for it to end: a cold build beside the launch's library
    index cost that index about 70 s (19.9 s listing, then a 90.7 s index vs 12 to 20 s, Mon 16 Nov 2026).
    Until this process has built once, the catalogue the last run kept answers at once instead, and one
    background revalidation builds the real one.
    """
    if _Cache.built is None and not _Cache.last_dropped:
        if _Cache.last_served is None:
            _Cache.last_served = _read_last(last_file(request))
        if _Cache.last_served is not None:
            if _claim_revalidation():
                _start_revalidation(request.app, backend)
            return _Cache.last_served
    return revalidate(request, backend)


def revalidate(request: Request, backend: StateBackend) -> Catalogue:
    """Build now (after the boot grace), keep the result for the next launch, and say if a kept answer was wrong."""
    boot_grace.for_app(request.app).wait()
    with _Cache.lock:
        catalogue = _build_catalogue_locked(request, backend)
        _after_build(request, catalogue)
    return catalogue


def _revalidate_logged(request: Request, backend: StateBackend) -> None:
    try:
        slots = len(revalidate(request, backend).slots)
    except Exception:  # noqa: BLE001  # a background thread logs its failure instead of dying unseen
        _log.exception("sampler: revalidating the kept catalogue failed; the next listing builds it")
        _Cache.last_dropped = True
        return
    _log.info("sampler: kept catalogue revalidated, %d slots", slots)


def _claim_revalidation() -> bool:
    """True for the one caller that starts this process's revalidation."""
    with _Cache.revalidation_lock:
        if _Cache.revalidation_started:
            return False
        _Cache.revalidation_started = True
        return True


def _start_revalidation(app: Any, backend: StateBackend) -> None:
    """Start the background build that replaces a kept answer (it waits for the boot grace first)."""
    request = Request({"type": "http", "app": app, "headers": []})
    threading.Thread(
        target=_revalidate_logged, args=(request, backend), name="sampler-catalogue-revalidate", daemon=True
    ).start()


def _build_catalogue_locked(request: Request, backend: StateBackend) -> Catalogue:
    sources = sources_for(request)
    stored_by_sid = sampler_store.load_all(state_db_path(request))
    rb = sampler_rekordbox.loop_cues()
    conn = state_db.open_ro(state_db_path(request))
    try:
        conn.execute("BEGIN")  # one snapshot: the signature and the rows it vouches for are read together
        signature: tuple[str | None, str | None] = conn.execute(
            _LISTING_SIGNATURE_SQL, (cue_store.CUE_FIELD,)
        ).fetchone()
        last = _Cache.built
        if (
            last is not None
            and last.listing_signature == signature
            and last.rekordbox == rb
            and last.stored == stored_by_sid
            and _fingerprints(conn, set(last.fingerprints)) == last.fingerprints
            and _stem_stamps(sources, request, list(last.stem_stamps)) == last.stem_stamps
        ):
            return last.catalogue
        cue_rows: dict[str, str] = dict(conn.execute(_CUE_ROWS_SQL, (cue_store.CUE_FIELD,)).fetchall())
        rb_by_sid = sampler_rekordbox.loops_by_stable_id(conn, rb)
        fingerprints = _fingerprints(conn, set(cue_rows) | set(rb_by_sid) | set(stored_by_sid))  # live tracks only
    finally:
        conn.close()

    regions_by_sid: dict[str, tuple[_RawRegion, ...]] = {}
    live_regions: dict[_RegionsKey, tuple[_RawRegion, ...]] = {}
    for sid in sorted(fingerprints):
        rkey = (cue_rows.get(sid), tuple(rb_by_sid.get(sid, ())))
        regions = _Cache.regions.get(rkey)
        if regions is None:
            regions = tuple(loop_regions(*rkey))
        live_regions[rkey] = regions
        captures = (stored_by_sid.get(sid) or sampler_store.TrackSamplerData()).captures
        regions += tuple(_RawRegion(SOURCE_CAPTURE, None, c["in_ms"], c["out_ms"], c["beats"], None) for c in captures)
        if regions:
            regions_by_sid[sid] = regions

    missing_meta = [sid for sid in regions_by_sid if (sid, fingerprints[sid]) not in _Cache.meta]
    if missing_meta:
        for sid, fetched in sources.meta(request, backend, missing_meta).items():
            _Cache.meta[(sid, fingerprints[sid])] = fetched

    slots: list[dict[str, Any]] = []
    recency: dict[str, str] = {}
    skipped = 0
    live: dict[_DerivedKey, _DerivedTrack] = {}
    stem_stamps: dict[str, Any] = {}
    for sid, regions in regions_by_sid.items():
        key = (sid, fingerprints[sid], regions)
        derived = _Cache.derived.get(key) or _derive(sources, request, sid, regions)
        live[key] = derived
        if not derived.has_grid:
            skipped += 1
            continue
        meta = _Cache.meta.get((sid, fingerprints[sid]))
        if meta is None:
            raise LookupError(f"sampler: live track {sid} has loops but the library listing has no row for it")
        stem_stamps[sid] = sources.stem_stamp(request, sid)  # a stem-set can land at any time: keyed on its stat
        stem_parts = _stem_parts(sources, request, sid, stem_stamps[sid])
        stored = stored_by_sid.get(sid) or sampler_store.TrackSamplerData()
        captures_by_region = {(c["in_ms"], c["out_ms"]): c for c in stored.captures}
        for d in derived.slots:
            slot_id = slot_id_of(sid, d.raw.source, d.region)
            row_meta = stored.meta.get(slot_id, {})
            capture = (
                captures_by_region.get((d.region.in_ms, d.region.out_ms)) if d.raw.source == SOURCE_CAPTURE else None
            )
            stamp = row_meta.get("updated_at") or (capture or {}).get("created_at")
            if stamp:
                recency[slot_id] = stamp
            slots.append(_slot_row(slot_id, sid, d, meta, stem_parts, row_meta, capture))
    # Keep only what this library still derives from, so moved cues and old fingerprints never pile up.
    _Cache.derived, _Cache.regions = live, live_regions
    _Cache.meta = {k: v for k, v in _Cache.meta.items() if fingerprints.get(k[0]) == k[1]}
    _Cache.stems = {k: v for k, v in _Cache.stems.items() if k[0] in stem_stamps and stem_stamps[k[0]] == k[1]}
    catalogue = Catalogue(slots=slots, skipped_no_grid=skipped, recency=recency, rekordbox=rb.status)
    _Cache.built = _Built(signature, rb, stored_by_sid, fingerprints, stem_stamps, catalogue)
    return catalogue
