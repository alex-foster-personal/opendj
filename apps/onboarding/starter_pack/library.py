"""Library side of a starter pack: ingest audio, move analysis, make the playlist.

Shared by the producer (export analysis out of a scratch state.db) and the
installer (attach that analysis to the user's tracks, no re-analysis). Analysis
travels as the stored ``record_json`` rows with ``stable_id`` blanked, and is
written back through :func:`apps.analysis.store.upsert_record`, the same write
boundary a local analysis run uses, so the canonical pointer and the scalar
projection are recomputed by the owning module rather than copied blind.

-Claude
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from apps.onboarding.starter_pack.config import PLAYLIST_VENDOR
from apps.onboarding.starter_pack.manifest import ANALYSIS_SCHEMA, StarterPackError


def state_db_path(data_dir: Path) -> Path:
    return data_dir / "state" / "state.db"


def ingest_audio(data_dir: Path, paths: list[Path], *, actor: str) -> dict[Path, str]:
    """Folder-ingest exactly ``paths``; return ``path -> stable_id``. Idempotent."""
    from apps.shared.state import db as state_db
    from apps.shared.state.ingest import folder as folder_ingest
    from apps.shared.state.writer import StateWriter

    conn = state_db.open_rw(state_db_path(data_dir))
    writer = StateWriter(conn, actor=actor)
    try:
        folder_ingest.ingest_folder(writer, paths, dry_run=False, restore_removed=True)
        mapping: dict[Path, str] = {}
        for path in paths:
            row = conn.execute(
                "SELECT stable_id FROM tracks WHERE deleted_at IS NULL AND file_path IN (?, ?)",
                (str(path), str(path.resolve())),
            ).fetchone()
            if row is None:
                raise StarterPackError("ingest_failed", f"{path} was not imported into the library")
            mapping[path] = str(row[0])
        return mapping
    finally:
        writer.close()
        conn.close()


def export_analysis(data_dir: Path, stable_id: str) -> dict[str, Any]:
    """Every stored analysis record for one track, identity blanked, stably ordered."""
    from apps.analysis import store

    rows = store.fetch_records(stable_ids=[stable_id], db_path=state_db_path(data_dir))
    records = []
    for row in sorted(rows, key=lambda r: (r["backend"], r["backend_version"])):
        record = json.loads(row["record_json"])
        record["stable_id"] = ""
        # Packs keep the float band lists older builds read (packed.py is storage only).
        waveform = (record.get("lanes") or {}).get("waveform")
        if isinstance(waveform, dict) and isinstance(waveform.get("payload"), dict):
            from apps.analysis_waveform.packed import expand_payload

            waveform["payload"] = expand_payload(waveform["payload"])
        records.append(record)
    if not records:
        raise StarterPackError("analysis_missing", f"no analysis stored for {stable_id}; the pack would re-analyse")
    return {"schema": ANALYSIS_SCHEMA, "records": records}


def attach_analysis(data_dir: Path, stable_id: str, payload: dict[str, Any]) -> int:
    """Write the pack's records under the user's ``stable_id``. Returns rows written or unchanged."""
    from apps.analysis import store
    from apps.analysis.record import AnalysisRecord

    if payload.get("schema") != ANALYSIS_SCHEMA or not isinstance(payload.get("records"), list):
        raise StarterPackError("analysis_invalid", f"analysis payload schema must be {ANALYSIS_SCHEMA}")
    conn = store.open_conn(state_db_path(data_dir))
    try:
        for raw in payload["records"]:
            record = AnalysisRecord.from_json(json.dumps({**raw, "stable_id": stable_id}))
            store.upsert_record(record, conn=conn, publish_live_event=False)
    finally:
        conn.close()
    return len(payload["records"])


def ensure_playlist(data_dir: Path, *, pack_id: str, name: str, stable_ids: list[str]) -> str:
    """Create (or reset to) the pack's playlist, in manifest order. Returns its id."""
    from apps.shared.state import db as state_db
    from apps.shared.state.writer import StateWriter
    from apps.shared.state.writer_common import compute_playlist_id

    vendor_pl_id = f"starter-pack:{pack_id}"
    playlist_id = compute_playlist_id(PLAYLIST_VENDOR, vendor_pl_id)
    conn = state_db.open_rw(state_db_path(data_dir))
    writer = StateWriter(conn, actor="starter-pack")
    try:
        writer.insert_playlist(playlist_id=playlist_id, name=name, vendor=PLAYLIST_VENDOR, vendor_pl_id=vendor_pl_id)
        writer.set_playlist_memberships(playlist_id, stable_ids)
    finally:
        writer.close()
        conn.close()
    return playlist_id


__all__ = ["attach_analysis", "ensure_playlist", "export_analysis", "ingest_audio", "state_db_path"]
