"""Bounded incoming-pull forecast before any library mutation or outgoing push.

Seven days triggers a new notice. At most 100,000 rows and 1,000 pages are read;
Truncated or moving observations report observed-prefix counts, never final totals.
The real apply engine runs on a SQLite backup with external trash publication off.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from apps.shared.platform_paths import load_path_map
from apps.shared.state import db as state_db
from apps.sync_hub import capabilities, client_recovery, conflict_trash, engine, protocol, sync_set
from apps.sync_hub.client_constants import PULL_LIMIT
from apps.sync_hub.client_transport_ops import _int_from, _machines_from, _rows_from, _transaction
from apps.sync_hub.engine_identity_map import load_identity_remap, prepare_spoke_identity
from apps.sync_hub.sync_forecast import FORECAST_SAMPLE_LIMIT, ForecastSample, IncomingForecast, write_forecast
from apps.sync_hub.track_local_path import path_projection_context
from apps.sync_hub.transport import API_PREFIX, HubTransport, SyncTransportError

FORECAST_STALE_AFTER = timedelta(days=7)
FORECAST_MAX_ROWS = 100_000
FORECAST_MAX_PAGES = 1_000
ForecastReason = tuple[
    Literal["first_sync", "stale_sync", "generation_reset", "unknown_age"], Literal["known", "unknown"]
]
log = logging.getLogger(__name__)


def forecast_reason(watermark: engine.Watermark, *, restored: bool, now: datetime) -> ForecastReason | None:
    """Unknown age is explicit, including invalid dates and backwards clocks."""
    age_status: Literal["known", "unknown"] = "known"
    age: timedelta | None = None
    if watermark.last_sync_at is not None:
        try:
            previous = datetime.fromisoformat(watermark.last_sync_at)
        except ValueError:
            age_status = "unknown"
        else:
            if previous.utcoffset() is None or now.utcoffset() is None:
                age_status = "unknown"
            else:
                age = now - previous
                if age < timedelta(0):
                    age_status = "unknown"
    if restored:
        return "generation_reset", age_status
    if watermark.last_sync_at is None:
        return "first_sync", age_status
    if age_status == "unknown":
        return "unknown_age", age_status
    if age is not None and age >= FORECAST_STALE_AFTER:
        return "stale_sync", age_status
    return None


def _remote_fence(channel: HubTransport, machine_id: str) -> tuple[int, str]:
    payload = channel.get(f"{API_PREFIX}/status", {"machine_id": machine_id})
    generation = payload.get("hub_generation")
    if not isinstance(generation, str) or not generation:
        raise SyncTransportError("forecast status lacks hub_generation")
    return _int_from(payload, "seq", "forecast status"), generation


def _local_fence(conn: sqlite3.Connection) -> tuple[int, int, int]:
    return engine.local_seq(conn), int(conn.execute("PRAGMA data_version").fetchone()[0]), conn.total_changes


def _pending_rows(
    channel: HubTransport,
    snapshot: sqlite3.Connection,
    machine_id: str,
    watermark: engine.Watermark,
) -> tuple[list[protocol.RowChange], int, bool]:
    pending: list[protocol.RowChange] = []
    cursor = watermark.last_pull_seq
    for _ in range(FORECAST_MAX_PAGES):
        payload = channel.get(
            f"{API_PREFIX}/pull",
            {
                "machine_id": machine_id,
                "since_seq": str(cursor),
                "limit": str(min(PULL_LIMIT, FORECAST_MAX_ROWS - len(pending))),
                "capabilities": capabilities.QUARANTINE_V1,
            },
        )
        incoming = _rows_from(payload, "forecast pull")
        room = FORECAST_MAX_ROWS - len(pending)
        pending.extend(incoming[:room])
        engine.merge_machines(snapshot, _machines_from(payload, "forecast pull"), caller_id=watermark.peer)
        sequence = _int_from(payload, "seq", "forecast pull")
        has_more = bool(payload.get("has_more", False))
        if len(incoming) > room:
            return pending, sequence, False
        if not has_more:
            return pending, sequence, True
        if sequence <= cursor:
            raise SyncTransportError("forecast pull did not advance its pagination cursor")
        cursor = sequence
        if len(pending) >= FORECAST_MAX_ROWS:
            return pending, cursor, False
    return pending, cursor, False


def _sample(change: protocol.RowChange) -> ForecastSample:
    artists_raw = change.values.get("artists_json")
    try:
        artists = json.loads(artists_raw) if isinstance(artists_raw, str) else []
    except json.JSONDecodeError:
        artists = []
    valid = tuple(artist for artist in artists if isinstance(artist, str)) if isinstance(artists, list) else ()
    title = change.values.get("title")
    return ForecastSample(change.pk[0], title if isinstance(title, str) else "", valid)


def _live_ids(conn: sqlite3.Connection) -> set[str]:
    return {str(row[0]) for row in conn.execute("SELECT stable_id FROM tracks WHERE deleted_at IS NULL")}


def _track_category(
    change: protocol.RowChange,
    before: set[str],
    after: set[str],
    collapsed: set[str],
    remapped: dict[str, str],
) -> str | None:
    stable_id = change.pk[0]
    if change.values.get("deleted_at") is not None:
        return None
    if stable_id in collapsed:
        return "collapses"
    if stable_id in before:
        return None
    if stable_id in after and stable_id not in remapped:
        return "adds"
    return "held"


def _classify(
    snapshot: sqlite3.Connection, pending: Sequence[protocol.RowChange], *, complete: bool
) -> dict[str, list[ForecastSample]]:
    before = _live_ids(snapshot)
    remap_before = load_identity_remap(snapshot)
    # A bounded partial window can omit a child's later parent. Tracks alone
    # still measure a useful lower bound without an invalid partial FK apply.
    changes = pending if complete else [change for change in pending if change.table == "tracks"]
    with _transaction(snapshot):
        engine.spoke_apply(snapshot, changes)
    remap_after = load_identity_remap(snapshot)
    new_pairs = {(loser, survivor) for loser, survivor in remap_after.items() if remap_before.get(loser) != survivor}
    collapsed_ids = {value for pair in new_pairs for value in pair}
    after = _live_ids(snapshot)
    tracks = {change.pk[0]: change for change in pending if change.table == "tracks"}
    categories: dict[str, list[ForecastSample]] = {"adds": [], "collapses": [], "held": []}
    for change in tracks.values():
        category = _track_category(change, before, after, collapsed_ids, remap_after)
        if category is not None:
            categories[category].append(_sample(change))
    return categories


def publish_forecast(  # noqa: PLR0913
    channel: HubTransport,
    conn: sqlite3.Connection,
    data_dir: Path,
    machine_id: str,
    watermark: engine.Watermark,
    *,
    generation: str,
    hub_seq: int,
    reason: ForecastReason,
    previous_sync_at: str | None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> IncomingForecast:
    """Persist a real snapshot forecast before returning to the mutating sync path."""
    local_before = _local_fence(conn)
    remote_before = _remote_fence(channel, machine_id)
    with TemporaryDirectory(prefix="opendj-sync-forecast-") as temporary:
        snapshot = state_db.open_rw(Path(temporary) / "state" / "state.db")
        try:
            conn.backup(snapshot)
            snapshot_seq = engine.local_seq(snapshot)
            with (
                conflict_trash.disabled_capture(),
                path_projection_context(machine_id=machine_id, path_map=load_path_map(data_dir)),
            ):
                client_recovery.collapse_location_twins(snapshot)
                if sync_set.library_has_identity_keys(snapshot) or load_identity_remap(snapshot):
                    prepare_spoke_identity(snapshot)
                pending, pulled_seq, complete = _pending_rows(channel, snapshot, machine_id, watermark)
                remote_after = _remote_fence(channel, machine_id)
                # A changing hub can move a parent out of a child's buffered
                # page window. Measure tracks only instead of applying an
                # inconsistent child snapshot as though it were complete.
                categories = _classify(snapshot, pending, complete=complete and remote_before == remote_after)
        finally:
            snapshot.close()
    moved = (
        remote_before != (hub_seq, generation)
        or remote_after != remote_before
        or _local_fence(conn) != local_before
        or snapshot_seq != local_before[0]
        or (complete and pulled_seq != remote_before[0])
    )
    status: Literal["complete", "moving", "incomplete"] = (
        "moving" if moved else ("complete" if complete else "incomplete")
    )
    report = IncomingForecast(
        created_at=clock().isoformat(),
        peer=watermark.peer,
        generation=generation,
        reason=reason[0],
        age_status=reason[1],
        previous_sync_at=previous_sync_at,
        source_pull_seq=watermark.last_pull_seq,
        observed_hub_seq=remote_before[0],
        observed_end_seq=remote_after[0],
        local_seq=local_before[0],
        status=status,
        adds=len(categories["adds"]),
        collapses=len(categories["collapses"]),
        held=len(categories["held"]),
        samples={category: tuple(samples[:FORECAST_SAMPLE_LIMIT]) for category, samples in categories.items()},
    )
    write_forecast(data_dir, report)
    log.info(
        "incoming-pull forecast persisted peer=%s status=%s adds=%d collapses=%d held=%d hub_seq=%d (excludes outgoing push)",
        report.peer,
        report.status,
        report.adds,
        report.collapses,
        report.held,
        report.observed_hub_seq,
    )
    return report
