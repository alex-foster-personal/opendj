"""Open DJ's own cue store: hot cues, memory cues, loops (CUES-01) and the
transition-in cue (AGENT-51).

Cues used to live only in rekordbox's ``djmdCue`` table, so a track with no
rekordbox mapping could not keep a single cue. They now live in ``state.db``
as the provenance-wrapped ``track_fields`` row ``cue_points`` that the state
layer reserved for them, which also puts them in the CloudSync set.

Ownership rule (JIK, Thu 1 Oct 2026: "our own, which should default to
including their rekordbox / other DJ app cues, duplicated on ingestion"):

* Ingest copies a DJ app's cues in with ``source`` set to that app
  (:func:`import_vendor_cues`). Re-ingesting keeps the copy current for as
  long as nobody has edited the track's cues in Open DJ.
* The first edit in Open DJ writes the whole set back with ``source='webui'``.
  From then on the set is Open DJ's, and ingest never overwrites it.
* A track ingested before this store existed has no row. Reads then fall
  back to the vendor cues the caller supplies, and the first edit seeds the
  row from them, so no rekordbox cue is lost by editing another slot.

The value is one JSON object per track::

    {"v": 1,
     "cues": [cue, ...],                      # every kind, sorted by in_ms
     "generations": {"A": 3, ...},            # per hot-cue slot, bumped per write
     "reversals": {"A": [reversal, ...]}}     # newest last, bounded

Revisions and reversal tokens keep the exact contract the rekordbox writer
had (``apps/adapters/rekordbox/writer.py``): an opaque CAS revision bound to
track, slot, slot generation and slot state, and single-use undo tokens that
only restore while the slot still holds the state their mutation produced.

This module owns no connection and opens no transaction. The caller holds
``BEGIN IMMEDIATE`` around a read-modify-write, exactly as the routes do.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

CUE_FIELD = "cue_points"
BLOB_VERSION = 1
HOT_CUE_SLOTS = "ABCDEFGH"
#: Source written by an edit made in Open DJ itself.
OWN_SOURCE: Final = "webui"
#: Undo tokens kept per slot. Older tokens answer HOT_CUE_REVERSAL_NOT_FOUND.
MAX_REVERSALS_PER_SLOT = 8

#: ``transition_in`` (AGENT-51, ADR-0128): at most one per track, no slot. It is
#: where the user expects an incoming transition to land, stored on a downbeat.
TRANSITION_IN_KIND: Final = "transition_in"
CUE_KINDS = ("hot_cue", "memory", "loop", TRANSITION_IN_KIND)

VendorCues = Callable[[], list[dict[str, Any]]]


class CueStoreError(Exception):
    """A refused cue operation, carrying the HTTP status and code it maps to."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        current_revision: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.current_revision = current_revision

    def detail(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.current_revision is not None:
            out["current_revision"] = self.current_revision
        return out


class HotCueSlotError(ValueError):
    """Unknown hot-cue slot letter."""


@dataclass(frozen=True)
class StoredCues:
    """A track's cue set as the store resolved it."""

    stable_id: str
    cues: list[dict[str, Any]]
    generations: dict[str, int]
    reversals: dict[str, list[dict[str, Any]]]
    #: ``track_fields.source`` of the row, or ``None`` when there is no row
    #: and ``cues`` came from the vendor fallback.
    source: str | None


# ---------- normalization ---------------------------------------------------


def _opt_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    return int(value)


def normalize_cue(raw: Mapping[str, Any]) -> dict[str, Any]:
    """One cue in the COMPONENT-MAP 2.3 shape, minus the derived ``is_loop``.

    Accepts the rows ``fetch_cues`` returns for rekordbox, so an imported cue
    and an Open DJ cue are byte-identical when they describe the same thing.
    """
    kind = str(raw["kind"])
    if kind not in CUE_KINDS:
        raise ValueError(f"unknown cue kind {kind!r}")
    slot = raw.get("slot")
    if kind == "hot_cue":
        if not isinstance(slot, str) or len(slot) != 1 or slot not in HOT_CUE_SLOTS:
            raise ValueError(f"hot cue needs a slot in {HOT_CUE_SLOTS}, got {slot!r}")
    else:
        slot = None
    in_ms = _opt_int(raw.get("in_ms"))
    if in_ms is None or in_ms < 0:
        raise ValueError(f"cue in_ms must be a non-negative integer, got {raw.get('in_ms')!r}")
    out_ms = _opt_int(raw.get("out_ms"))
    if out_ms is not None and out_ms <= 0:
        out_ms = None
    return {
        "kind": kind,
        "slot": slot,
        "in_ms": in_ms,
        "out_ms": out_ms,
        "active_loop": bool(raw.get("active_loop")),
        "beat_loop_size": _opt_int(raw.get("beat_loop_size")),
        "color_table_index": _opt_int(raw.get("color_table_index")),
        "comment": raw.get("comment") or None,
    }


def _sorted(cues: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (dict(c) for c in cues),
        key=lambda c: (c["in_ms"], c["kind"], c["slot"] or ""),
    )


def cue_view(cue: Mapping[str, Any]) -> dict[str, Any]:
    """The wire shape: the stored cue plus ``is_loop``."""
    out_ms = cue["out_ms"]
    is_loop = bool(out_ms is not None and out_ms > 0)
    return {**cue, "out_ms": out_ms if is_loop else None, "is_loop": is_loop}


def _slot_to_index(slot: str) -> int:
    if len(slot) != 1 or slot not in HOT_CUE_SLOTS:
        raise HotCueSlotError(f"unsupported hot-cue slot {slot!r}; only {HOT_CUE_SLOTS}")
    return HOT_CUE_SLOTS.index(slot)


# ---------- reading ---------------------------------------------------------


def read_row(conn: sqlite3.Connection, stable_id: str) -> tuple[dict[str, Any], str] | None:
    """The stored blob and its source, or ``None`` when the track has no row."""
    row = conn.execute(
        "SELECT value_json, source FROM track_fields WHERE stable_id = ? AND field_name = ?",
        (stable_id, CUE_FIELD),
    ).fetchone()
    if row is None:
        return None
    value = json.loads(row[0])
    if not isinstance(value, dict) or value.get("v") != BLOB_VERSION:
        raise ValueError(f"cue_points for {stable_id} is not a v{BLOB_VERSION} cue set: {row[0][:80]!r}")
    return value, str(row[1])


def _valid_vendor_cues(raw: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The vendor cues ``normalize_cue`` accepts, the rest dropped.

    Vendor rows are another app's data: one with no position or a slot we do
    not model must not turn the whole track's cue list into a 500. Own stored
    rows still raise, because a corrupt own row is ours to see.
    """
    cues: list[dict[str, Any]] = []
    for row in raw:
        try:
            cues.append(normalize_cue(row))
        except (KeyError, TypeError, ValueError):
            continue
    return cues


def load(
    conn: sqlite3.Connection,
    stable_id: str,
    vendor_cues: VendorCues | None = None,
) -> StoredCues:
    """The track's cue set: the stored row, else the vendor fallback."""
    stored = read_row(conn, stable_id)
    if stored is not None:
        blob, source = stored
        return StoredCues(
            stable_id=stable_id,
            cues=_sorted(normalize_cue(c) for c in blob.get("cues", [])),
            generations={str(k): int(v) for k, v in blob.get("generations", {}).items()},
            reversals={str(k): list(v) for k, v in blob.get("reversals", {}).items()},
            source=source,
        )
    fallback = vendor_cues() if vendor_cues is not None else []
    return StoredCues(
        stable_id=stable_id,
        cues=_sorted(_valid_vendor_cues(fallback)),
        generations={},
        reversals={},
        source=None,
    )


def stored_cues_view(conn: sqlite3.Connection, stable_id: str) -> list[dict[str, Any]] | None:
    """Wire-shape cues from the stored row, or ``None`` when there is none."""
    stored = read_row(conn, stable_id)
    if stored is None:
        return None
    blob, _source = stored
    return [cue_view(c) for c in _sorted(normalize_cue(c) for c in blob.get("cues", []))]


def _slot_cue(cues: list[dict[str, Any]], slot: str) -> dict[str, Any] | None:
    found = [c for c in cues if c["kind"] == "hot_cue" and c["slot"] == slot]
    if len(found) > 1:
        raise CueStoreError(500, "HOT_CUE_SLOT_CORRUPT", f"slot {slot} holds {len(found)} cues")
    return found[0] if found else None


def revision(stable_id: str, slot: str, generation: int, cue: Mapping[str, Any] | None) -> str:
    """Opaque CAS token bound to track, slot, slot generation and exact state."""
    encoded = json.dumps(
        {"stable_id": stable_id, "slot": slot, "generation": generation, "cue": cue},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _slot_revision(state: StoredCues, slot: str) -> str:
    return revision(state.stable_id, slot, state.generations.get(slot, 0), _slot_cue(state.cues, slot))


def hot_cue_slots(state: StoredCues) -> list[dict[str, Any]]:
    """All eight slots with their revisions, empty slots included."""
    out = []
    for slot in HOT_CUE_SLOTS:
        cue = _slot_cue(state.cues, slot)
        rev = _slot_revision(state, slot)
        out.append(
            {
                "slot": slot,
                "cue": {**cue_view(cue), "revision": rev} if cue else None,
                "revision": rev,
            }
        )
    return out


# ---------- writing ---------------------------------------------------------


def _blob(state: StoredCues) -> dict[str, Any]:
    return {
        "v": BLOB_VERSION,
        "cues": _sorted(state.cues),
        "generations": dict(sorted(state.generations.items())),
        "reversals": dict(sorted(state.reversals.items())),
    }


def _require_revision(expected: str, current: str) -> None:
    if not expected:
        raise CueStoreError(428, "HOT_CUE_REVISION_REQUIRED", "hot-cue mutation requires an If-Match revision")
    if expected != current:
        raise CueStoreError(
            409,
            "HOT_CUE_REVISION_CONFLICT",
            "hot-cue slot changed since it was read",
            current_revision=current,
        )


def _validate_position(in_ms: int, duration_ms: int | None) -> None:
    if isinstance(in_ms, bool) or not isinstance(in_ms, int) or in_ms < 0:
        raise CueStoreError(422, "INVALID_CUE_POSITION", "in_ms must be a non-negative integer")
    if duration_ms is not None and in_ms > duration_ms:
        raise CueStoreError(
            422,
            "INVALID_CUE_POSITION",
            f"in_ms must satisfy 0 <= in_ms <= {duration_ms}, got {in_ms}",
        )


def _validate_loop_end(in_ms: int, out_ms: int | None, duration_ms: int | None) -> None:
    """A loop hot cue's end must come after its start and inside the track."""
    if out_ms is None:
        return
    if isinstance(out_ms, bool) or not isinstance(out_ms, int) or out_ms <= in_ms:
        raise CueStoreError(
            422, "INVALID_LOOP_END", f"out_ms must be an integer after in_ms {in_ms}, got {out_ms!r}"
        )
    if duration_ms is not None and out_ms > duration_ms:
        raise CueStoreError(
            422, "INVALID_LOOP_END", f"out_ms must satisfy out_ms <= {duration_ms}, got {out_ms}"
        )


def _reversal_id(stable_id: str, slot: str) -> str:
    scope = hashlib.sha256(stable_id.encode("utf-8")).hexdigest()[:12]
    return f"{scope}.{slot}.{secrets.token_hex(12)}"


def _mutate_slot(
    state: StoredCues,
    slot: str,
    new_cue: dict[str, Any] | None,
    *,
    record_reversal: bool,
) -> tuple[StoredCues, str, str | None]:
    """Replace one slot. Returns the new state, its revision, and a reversal id."""
    stable_id = state.stable_id
    preimage = _slot_cue(state.cues, slot)
    cues = [c for c in state.cues if not (c["kind"] == "hot_cue" and c["slot"] == slot)]
    if new_cue is not None:
        cues.append(new_cue)
    generations = {**state.generations, slot: state.generations.get(slot, 0) + 1}
    post_revision = revision(stable_id, slot, generations[slot], new_cue)
    reversals = {k: list(v) for k, v in state.reversals.items()}
    reversal_id = None
    if record_reversal:
        reversal_id = _reversal_id(stable_id, slot)
        history = reversals.get(slot, [])
        history.append(
            {
                "id": reversal_id,
                "preimage": preimage,
                "post_revision": post_revision,
                "consumed": False,
            }
        )
        reversals[slot] = history[-MAX_REVERSALS_PER_SLOT:]
    new_state = StoredCues(
        stable_id=stable_id,
        cues=_sorted(cues),
        generations=generations,
        reversals=reversals,
        source=OWN_SOURCE,
    )
    return new_state, post_revision, reversal_id


WriteBlob = Callable[[dict[str, Any]], None]


def save_hot_cue(  # noqa: PLR0913  # the CAS write takes the whole cue: span, label, colour, bound, sink
    state: StoredCues,
    slot: str,
    in_ms: int,
    *,
    expected_revision: str,
    comment: str | None,
    color_table_index: int | None,
    duration_ms: int | None,
    write: WriteBlob,
    out_ms: int | None = None,
) -> dict[str, Any]:
    """CAS-save a hot cue. ``write`` persists the new blob inside the caller's tx.

    ``out_ms`` makes it a loop hot cue (HOTCUE-LOOP-01): rekordbox stores a
    hot cue set during an active loop as that loop, start and end, and a
    press re-engages it. ``None`` saves a point cue.
    """
    _slot_to_index(slot)
    _validate_position(in_ms, duration_ms)
    _validate_loop_end(in_ms, out_ms, duration_ms)
    _require_revision(expected_revision, _slot_revision(state, slot))
    cue = normalize_cue(
        {
            "kind": "hot_cue",
            "slot": slot,
            "in_ms": in_ms,
            "out_ms": out_ms,
            "color_table_index": color_table_index,
            "comment": comment,
        }
    )
    new_state, rev, reversal_id = _mutate_slot(state, slot, cue, record_reversal=True)
    write(_blob(new_state))
    return {
        "cue": {**cue_view(cue), "revision": rev},
        "revision": rev,
        "reversal": {"reversal_id": reversal_id},
    }


def clear_hot_cue(
    state: StoredCues,
    slot: str,
    *,
    expected_revision: str,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-clear a hot cue (a no-op on an empty slot still bumps its generation)."""
    _slot_to_index(slot)
    _require_revision(expected_revision, _slot_revision(state, slot))
    new_state, rev, reversal_id = _mutate_slot(state, slot, None, record_reversal=True)
    write(_blob(new_state))
    return {"cue": None, "revision": rev, "reversal": {"reversal_id": reversal_id}}


def _unconsumed_reversal(state: StoredCues, slot: str, reversal_id: str) -> dict[str, Any]:
    """The reversal entry a token names, checked for scope and single use."""
    scope = hashlib.sha256(state.stable_id.encode("utf-8")).hexdigest()[:12]
    parts = reversal_id.split(".")
    if len(parts) != 3 or parts[0] != scope or parts[1] != slot:
        raise CueStoreError(
            409,
            "HOT_CUE_REVERSAL_SCOPE_CONFLICT",
            "reversal token belongs to another track or slot",
        )
    entry = next((r for r in state.reversals.get(slot, []) if r["id"] == reversal_id), None)
    if entry is None:
        raise CueStoreError(404, "HOT_CUE_REVERSAL_NOT_FOUND", "unknown reversal token")
    if entry["consumed"]:
        raise CueStoreError(409, "HOT_CUE_REVERSAL_CONSUMED", "reversal token already used")
    return entry


def _undo_memory_side(state: StoredCues, entry: Mapping[str, Any], *, current_revision: str) -> StoredCues:
    """Undo the memory-side half of a convert (CUES-16920); other entries pass through unchanged.

    The added copy goes even if it was flagged active since. A removed cue comes
    back inactive when another loop went active, and is refused with 409
    ``MEMORY_CUE_EXISTS`` when a newer memory cue took its place.
    """
    if "memory_added" in entry:
        added = normalize_cue(entry["memory_added"])
        match = next((c for c in state.cues if {**c, "active_loop": False} == added), None)
        return _bump_memory_scope(state, [c for c in state.cues if c is not match])
    if "memory_removed" in entry:
        removed = normalize_cue(entry["memory_removed"])
        _refuse_near_memory_cue(state, removed["in_ms"], current_revision=current_revision)
        removed["active_loop"] = removed["active_loop"] and active_memory_loop(state) is None
        return _bump_memory_scope(state, [*state.cues, removed])
    return state


def restore_hot_cue(
    state: StoredCues,
    slot: str,
    *,
    expected_revision: str,
    reversal_id: str,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-restore one single-use reversal token."""
    _slot_to_index(slot)
    entry = _unconsumed_reversal(state, slot, reversal_id)
    current = _slot_revision(state, slot)
    _require_revision(expected_revision, current)
    if entry["post_revision"] != current:
        raise CueStoreError(
            409,
            "HOT_CUE_REVERSAL_STALE",
            "hot-cue slot changed after the reversible mutation",
            current_revision=current,
        )
    preimage = entry["preimage"]
    restored = normalize_cue(preimage) if preimage is not None else None
    new_state, rev, _ = _mutate_slot(state, slot, restored, record_reversal=False)
    new_state.reversals[slot] = [
        {**r, "consumed": True} if r["id"] == reversal_id else r for r in new_state.reversals.get(slot, [])
    ]
    new_state = _undo_memory_side(new_state, entry, current_revision=current)
    write(_blob(new_state))
    return {
        "cue": {**cue_view(restored), "revision": rev} if restored else None,
        "revision": rev,
    }


# ---------- transition-in cue (AGENT-51) ------------------------------------


def transition_in_cue(state: StoredCues) -> dict[str, Any] | None:
    """The track's transition-in cue in wire shape, or ``None``."""
    found = [c for c in state.cues if c["kind"] == TRANSITION_IN_KIND]
    if len(found) > 1:
        raise CueStoreError(500, "TRANSITION_IN_CORRUPT", f"track holds {len(found)} transition-in cues")
    return cue_view(found[0]) if found else None


def save_transition_in(
    state: StoredCues,
    in_ms: int,
    *,
    duration_ms: int | None,
    write: WriteBlob,
) -> dict[str, Any]:
    """Set (or move) the one transition-in cue. ``in_ms`` is already on a downbeat.

    Last write wins, with no revision: unlike a hot-cue slot there is one cue
    and no performance action reads it mid-gesture, so a CAS round trip would
    buy nothing. The rest of the cue set, hot cues included, is untouched.
    """
    _validate_position(in_ms, duration_ms)
    cue = normalize_cue({"kind": TRANSITION_IN_KIND, "in_ms": in_ms})
    others = [c for c in state.cues if c["kind"] != TRANSITION_IN_KIND]
    write(_blob(replace(state, cues=_sorted([*others, cue]))))
    return cue_view(cue)


def clear_transition_in(state: StoredCues, *, write: WriteBlob) -> bool:
    """Remove the transition-in cue. Returns False (and writes nothing) when there was none."""
    others = [c for c in state.cues if c["kind"] != TRANSITION_IN_KIND]
    if len(others) == len(state.cues):
        return False
    write(_blob(replace(state, cues=others)))
    return True


# ---------- active memory loop (rekordbox / CDJ ACTIVE LOOP) -----------------

#: ``generations`` key for the track-scoped memory-loop revision. Hot-cue code
#: only reads the A-H keys, so slot revisions never move when it is bumped.
ACTIVE_LOOP_SCOPE: Final = "active_loop"


def _memory_loops(cues: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(c) for c in cues if c["kind"] == "loop"]


def memory_loops_revision(state: StoredCues) -> str:
    """CAS token over the track's memory cues and loops (the active-loop scope).

    Memory point cues (CUES-15649) join the hashed state only when the track has
    some, so a track with none keeps the token it had before they were writable.
    """
    scoped: dict[str, Any] = {"loops": _memory_loops(state.cues)}
    points = [dict(c) for c in state.cues if c["kind"] == "memory"]
    if points:
        scoped["memory"] = points
    return revision(
        state.stable_id,
        ACTIVE_LOOP_SCOPE,
        state.generations.get(ACTIVE_LOOP_SCOPE, 0),
        scoped,
    )


def active_memory_loop(state: StoredCues) -> dict[str, Any] | None:
    """The first memory loop flagged active, in wire shape, or ``None``."""
    found = next((c for c in state.cues if c["kind"] == "loop" and c["active_loop"]), None)
    return cue_view(found) if found else None


def memory_cues_view(state: StoredCues) -> dict[str, Any]:
    """Memory cues and loops in wire shape, plus the memory-loop revision."""
    return {
        "cues": [cue_view(c) for c in state.cues if c["kind"] in ("memory", "loop")],
        "revision": memory_loops_revision(state),
    }


def set_active_loop(
    state: StoredCues,
    in_ms: int,
    active: bool,
    *,
    expected_revision: str,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-flag the memory loop at ``in_ms`` active (clearing any other) or not."""
    _require_revision(expected_revision, memory_loops_revision(state))
    at_position = [c for c in state.cues if c["in_ms"] == in_ms]
    if not at_position:
        raise CueStoreError(404, "MEMORY_CUE_NOT_FOUND", f"no cue at in_ms {in_ms}")
    loops = [c for c in at_position if c["kind"] == "loop"]
    if not loops:
        raise CueStoreError(409, "CUE_NOT_A_MEMORY_LOOP", f"the cue at in_ms {in_ms} is not a memory loop")
    if len(loops) > 1:
        raise CueStoreError(409, "MEMORY_LOOP_AMBIGUOUS", f"{len(loops)} memory loops start at in_ms {in_ms}")
    target = loops[0]
    cues = [
        {**c, "active_loop": c is target and active} if c["kind"] == "loop" else c for c in state.cues
    ]
    generations = {**state.generations, ACTIVE_LOOP_SCOPE: state.generations.get(ACTIVE_LOOP_SCOPE, 0) + 1}
    new_state = replace(state, cues=_sorted(cues), generations=generations, source=OWN_SOURCE)
    write(_blob(new_state))
    return {**memory_cues_view(new_state), "active": active_memory_loop(new_state)}


#: CUES-15649: a memory cue this close to an existing one is the same cue, so
#: a second MEMORY press is refused rather than stored twice.
MEMORY_CUE_DUPLICATE_MS: Final = 10


def _bump_memory_scope(state: StoredCues, cues: list[dict[str, Any]]) -> StoredCues:
    generations = {**state.generations, ACTIVE_LOOP_SCOPE: state.generations.get(ACTIVE_LOOP_SCOPE, 0) + 1}
    return replace(state, cues=_sorted(cues), generations=generations, source=OWN_SOURCE)


def _refuse_near_memory_cue(state: StoredCues, in_ms: int, *, current_revision: str) -> None:
    """409 ``MEMORY_CUE_EXISTS`` when a memory cue or loop starts within ``MEMORY_CUE_DUPLICATE_MS``."""
    near = next(
        (
            c
            for c in state.cues
            if c["kind"] in ("memory", "loop") and abs(c["in_ms"] - in_ms) <= MEMORY_CUE_DUPLICATE_MS
        ),
        None,
    )
    if near is not None:
        raise CueStoreError(
            409,
            "MEMORY_CUE_EXISTS",
            f"a memory cue already starts at in_ms {near['in_ms']}, within {MEMORY_CUE_DUPLICATE_MS} ms of {in_ms}",
            current_revision=current_revision,
        )


def add_memory_cue(
    state: StoredCues,
    in_ms: int,
    *,
    out_ms: int | None,
    expected_revision: str,
    duration_ms: int | None,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-add a memory cue at ``in_ms`` (CUES-15649); ``out_ms`` stores a memory loop.

    Refused with 409 ``MEMORY_CUE_EXISTS`` when a memory cue or loop already
    starts within ``MEMORY_CUE_DUPLICATE_MS`` of ``in_ms``.
    """
    _validate_position(in_ms, duration_ms)
    _validate_loop_end(in_ms, out_ms, duration_ms)
    _require_revision(expected_revision, memory_loops_revision(state))
    _refuse_near_memory_cue(state, in_ms, current_revision=memory_loops_revision(state))
    cue = normalize_cue({"kind": "loop" if out_ms is not None else "memory", "in_ms": in_ms, "out_ms": out_ms})
    new_state = _bump_memory_scope(state, [*state.cues, cue])
    write(_blob(new_state))
    return {**memory_cues_view(new_state), "active": active_memory_loop(new_state)}


def delete_memory_cue(
    state: StoredCues,
    in_ms: int,
    *,
    expected_revision: str,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-delete the memory cue or loop that starts at ``in_ms`` (CUES-15649)."""
    _require_revision(expected_revision, memory_loops_revision(state))
    at_position = [c for c in state.cues if c["kind"] in ("memory", "loop") and c["in_ms"] == in_ms]
    if not at_position:
        raise CueStoreError(404, "MEMORY_CUE_NOT_FOUND", f"no memory cue at in_ms {in_ms}")
    if len(at_position) > 1:
        raise CueStoreError(409, "MEMORY_CUE_AMBIGUOUS", f"{len(at_position)} memory cues start at in_ms {in_ms}")
    target = at_position[0]
    new_state = _bump_memory_scope(state, [c for c in state.cues if c is not target])
    write(_blob(new_state))
    return {**memory_cues_view(new_state), "active": active_memory_loop(new_state)}


# ---------- convert hot cue <-> memory cue (CUES-16920) ----------------------


def _converted(cue: Mapping[str, Any], kind: str, slot: str | None) -> dict[str, Any]:
    """``cue`` as another kind, keeping position, loop range, comment and colour exactly."""
    return normalize_cue(
        {
            "kind": kind,
            "slot": slot,
            "in_ms": cue["in_ms"],
            "out_ms": cue["out_ms"],
            "beat_loop_size": cue["beat_loop_size"],
            "color_table_index": cue["color_table_index"],
            "comment": cue["comment"],
        }
    )


def _mark_reversal(state: StoredCues, slot: str, reversal_id: str | None, **memory_change: Any) -> StoredCues:
    """Record the memory-side half of a convert on its reversal entry, so a restore undoes both."""
    history = [{**r, **memory_change} if r["id"] == reversal_id else r for r in state.reversals.get(slot, [])]
    return replace(state, reversals={**state.reversals, slot: history})


def _convert_result(
    state: StoredCues, slot: str, cue: Mapping[str, Any], rev: str, reversal_id: str | None
) -> dict[str, Any]:
    return {
        "slot": slot,
        "cue": {**cue_view(cue), "revision": rev},
        "revision": rev,
        "memory_revision": memory_loops_revision(state),
        "reversal": {"reversal_id": reversal_id},
    }


def hot_cue_to_memory(
    state: StoredCues,
    slot: str,
    *,
    expected_revision: str,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-move the slot's hot cue to a memory cue, or a memory loop when it has an end (CUES-16920).

    If-Match is the slot revision. The slot empties and its reversal token
    restores it, taking the memory copy back out.
    """
    _slot_to_index(slot)
    _require_revision(expected_revision, _slot_revision(state, slot))
    cue = _slot_cue(state.cues, slot)
    if cue is None:
        raise CueStoreError(404, "HOT_CUE_SLOT_EMPTY", f"slot {slot} holds no hot cue")
    _refuse_near_memory_cue(state, cue["in_ms"], current_revision=_slot_revision(state, slot))
    memory = _converted(cue, "loop" if cue["out_ms"] is not None else "memory", None)
    cleared, rev, reversal_id = _mutate_slot(state, slot, None, record_reversal=True)
    new_state = _mark_reversal(
        _bump_memory_scope(cleared, [*cleared.cues, memory]), slot, reversal_id, memory_added=memory
    )
    write(_blob(new_state))
    return _convert_result(new_state, slot, memory, rev, reversal_id)


def memory_cue_to_hot_cue(
    state: StoredCues,
    in_ms: int,
    slot: str,
    *,
    replace_existing: bool,
    expected_revision: str,
    write: WriteBlob,
) -> dict[str, Any]:
    """CAS-move the memory cue at ``in_ms`` into hot cue ``slot`` (CUES-16920).

    If-Match is the memory revision. An occupied slot is refused with 409
    ``HOT_CUE_SLOT_OCCUPIED`` unless ``replace_existing``.
    """
    _slot_to_index(slot)
    _require_revision(expected_revision, memory_loops_revision(state))
    at_position = [c for c in state.cues if c["kind"] in ("memory", "loop") and c["in_ms"] == in_ms]
    if not at_position:
        raise CueStoreError(404, "MEMORY_CUE_NOT_FOUND", f"no memory cue at in_ms {in_ms}")
    if len(at_position) > 1:
        raise CueStoreError(409, "MEMORY_CUE_AMBIGUOUS", f"{len(at_position)} memory cues start at in_ms {in_ms}")
    source = at_position[0]
    if _slot_cue(state.cues, slot) is not None and not replace_existing:
        raise CueStoreError(
            409,
            "HOT_CUE_SLOT_OCCUPIED",
            f"slot {slot} already holds a hot cue; send replace: true to overwrite",
            current_revision=memory_loops_revision(state),
        )
    hot = _converted(source, "hot_cue", slot)
    without_source = replace(state, cues=[c for c in state.cues if c is not source])
    filled, rev, reversal_id = _mutate_slot(without_source, slot, hot, record_reversal=True)
    new_state = _mark_reversal(_bump_memory_scope(filled, filled.cues), slot, reversal_id, memory_removed=dict(source))
    write(_blob(new_state))
    return _convert_result(new_state, slot, hot, rev, reversal_id)


# ---------- ingest ----------------------------------------------------------


def import_vendor_cues(
    set_field: Callable[..., bool],
    conn: sqlite3.Connection,
    stable_id: str,
    cues: Iterable[Mapping[str, Any]],
    *,
    source: str,
    modified_at: str,
) -> bool:
    """Copy a DJ app's cues in at ingest. Returns True when the row changed.

    ``set_field`` is ``StateWriter.set_field``. The copy is skipped when the
    track's cues already belong to Open DJ or to a different app, and when the
    track has no row and the app has no cues (nothing to copy).
    """
    normalized = _sorted(normalize_cue(c) for c in cues)
    existing = read_row(conn, stable_id)
    if existing is None:
        if not normalized:
            return False
        blob = {"v": BLOB_VERSION, "cues": normalized, "generations": {}, "reversals": {}}
    else:
        current, current_source = existing
        if current_source != source:
            return False
        blob = {**current, "cues": normalized}
    return bool(set_field(stable_id, CUE_FIELD, blob, source=source, modified_at=modified_at))


__all__ = [
    "ACTIVE_LOOP_SCOPE",
    "BLOB_VERSION",
    "CUE_FIELD",
    "HOT_CUE_SLOTS",
    "OWN_SOURCE",
    "TRANSITION_IN_KIND",
    "CueStoreError",
    "HotCueSlotError",
    "StoredCues",
    "VendorCues",
    "WriteBlob",
    "active_memory_loop",
    "clear_hot_cue",
    "clear_transition_in",
    "cue_view",
    "hot_cue_slots",
    "import_vendor_cues",
    "load",
    "memory_cues_view",
    "memory_loops_revision",
    "normalize_cue",
    "read_row",
    "restore_hot_cue",
    "revision",
    "save_hot_cue",
    "save_transition_in",
    "set_active_loop",
    "stored_cues_view",
    "transition_in_cue",
]
