"""Cheap, pinned inputs for grid-fit currentness (GRIDFIT-02, issue #11544).

No PCM or activation arrays are read here while taking a snapshot. Source
selection and edits follow /anlz; only unedited rekordbox grids are judged.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from apps.adapters.rekordbox import config
from apps.adapters.rekordbox.errors import _open_ro
from apps.adapters.rekordbox.models import RbRowMeta
from apps.analysis import canonical, selection
from apps.analysis_beatgrid.activations import ActivationsMissing, load_activations
from apps.shared.platform_paths import AssetResolver
from apps.shared.state import grid_edit
from apps.webui.server import library_playable
from apps.webui.server.grid_quality_scan import _grid_identity
from apps.webui.server.rb_vendor_pkg.anlz_missing_analysis import own_beatgrid_served_when_vendor_absent
from apps.webui.server.rb_vendor_pkg.lead_in_shift import anlz_lead_in_s
from apps.webui.server.rb_vendor_pkg.track_rows import bulk_rb_meta

MAX_DURATION_S = 600.0
MAX_PCM_BYTES = 128 * 1024 * 1024


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def file_identity(path: Path | None) -> str:
    """Path, mtime and size without reading file contents."""
    if path is None:
        return "none"
    try:
        stat = path.stat()
    except OSError:
        return "missing"
    return f"file:{_digest(str(path))}:{stat.st_mtime_ns}:{stat.st_size}"


@dataclass(frozen=True)
class ActivationSnapshot:
    identity: str
    path: Path | None = None
    blob: str | None = None


def _activation_row(stable_id: str) -> tuple[tuple[str, str, str, str] | None, bool]:
    """Read canonical first; only a missing pointer permits newest backfill."""
    conn = _open_ro(config.STATE_DB, "STATE_DB")
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        pointed = (
            canonical.canonical_record_json(conn, stable_id, "beatgrid") if "analysis_canonical" in tables else None
        )
        if pointed is not None:
            backend, version, record_json = pointed
            analyzed_at = conn.execute(
                "SELECT analyzed_at FROM analysis WHERE stable_id=? AND backend=? AND backend_version=?",
                (stable_id, backend, version),
            ).fetchone()[0]
            row = (backend, version, analyzed_at, record_json)
        elif "analysis" in tables:
            row = conn.execute(
                "SELECT backend, backend_version, analyzed_at, record_json FROM analysis"
                " WHERE stable_id=? AND backend='own_beatgrid.backfill'"
                " ORDER BY analyzed_at DESC, backend_version DESC LIMIT 1",
                (stable_id,),
            ).fetchone()
        else:
            row = None
    finally:
        conn.close()
    return row, bool(pointed)


def activation_snapshot(stable_id: str, resolver: AssetResolver) -> ActivationSnapshot:
    """Pin row and artifact metadata without opening activation arrays."""
    row, pointed = _activation_row(stable_id)
    if row is None:
        return ActivationSnapshot("no-row")
    record = json.loads(row[3])
    ref = (record.get("features_blob") or {}).get("activations")
    if not ref:
        lane = (record.get("lanes") or {}).get("beatgrid") or {}
        ref = (lane.get("payload") or {}).get("activations") or {}
    # The record digest also pins own-grid content when its backend version
    # is reused. None of these metadata operations opens an NPZ archive.
    identity = (bool(pointed), *row[:3], _digest(record), ref)
    if ref.get("npz"):
        path = resolver.resolve_asset_path(str(ref["npz"])).resolved
        return ActivationSnapshot(_digest((identity, str(path), file_identity(path))), path=path)
    if ref.get("blob"):
        return ActivationSnapshot(_digest(identity), blob=ref["blob"])
    return ActivationSnapshot(_digest((identity, "no-reference")))


def load_logits(snapshot: ActivationSnapshot) -> tuple[np.ndarray, float] | None:
    """Load only the already-pinned reference, never reselect a row."""
    if snapshot.path is None and snapshot.blob is None:
        return None
    try:
        arrays = (
            load_activations(npz=str(snapshot.path))
            if snapshot.path is not None
            else load_activations(blob=snapshot.blob)
        )
    except ActivationsMissing:
        return None
    return arrays["beat"], float(arrays["fps"])


@dataclass(frozen=True)
class Subject:
    stable_id: str
    grid_version: str
    dat_path: Path | None
    grid_reason: str | None
    audio_path: Path | None
    audio_version: str
    lead_in_s: float
    activations: ActivationSnapshot
    scope_reason: str | None


def _selected_source(conn: sqlite3.Connection, sid: str, meta: RbRowMeta | None) -> grid_edit.GridSource:
    source = selection.effective_source_for_track(conn, "beatgrid", has_rb_mapping=meta is not None)
    if (
        source == "rbx"
        and meta is not None
        and not meta.analysis_data_path
        and own_beatgrid_served_when_vendor_absent(sid, config.STATE_DB)
    ):
        source = "own"
    return "own" if source == "own" else "rekordbox"


def subjects(stable_ids: list[str] | None) -> list[Subject]:
    """Snapshot all cheap inputs before deciding whether any decode is needed."""
    conn = _open_ro(config.STATE_DB, "STATE_DB")
    try:
        paths = (
            library_playable.local_audio_paths(conn, stable_ids)
            if stable_ids is not None
            else {sid: Path(path) for sid, path in library_playable.scan_playability(conn).present}
        )
        ids = list(paths) if stable_ids is None else list(stable_ids)
        metas = bulk_rb_meta(ids)
        resolver = AssetResolver()
        out = []
        for sid in ids:
            meta = metas.get(sid)
            label = _selected_source(conn, sid, meta)
            edit = grid_edit.read(conn, sid).for_source(label)
            activations = activation_snapshot(sid, resolver)
            reason: str | None
            scope_reason: str | None
            if label == "own":
                grid_version, dat_path, reason, lead_in = "own", None, "no_rekordbox_grid", 0.0
                scope_reason = "own_grid_not_evaluated" if activations.identity != "no-row" else reason
            else:
                _source, grid_version, dat_path, reason = _grid_identity(meta, resolver)
                lead_in = anlz_lead_in_s(meta.folder_path) if meta is not None and dat_path is not None else 0.0
                scope_reason = None if edit.is_identity() else "edited_grid_not_evaluated"
            version = _digest(
                (grid_version, edit.as_dict(), activations.identity, lead_in, MAX_DURATION_S, MAX_PCM_BYTES)
            )
            audio = paths.get(sid)
            out.append(
                Subject(
                    sid,
                    f"fit-inputs-v2:{label}:{version}",
                    dat_path,
                    reason,
                    audio,
                    file_identity(audio),
                    lead_in,
                    activations,
                    scope_reason,
                )
            )
        return out
    finally:
        conn.close()
