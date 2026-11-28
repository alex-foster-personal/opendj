"""Genre inference id selection for jobs and performance attention."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from types import SimpleNamespace

from apps.adapters.rekordbox import config as rb_config
from apps.shared.non_music import is_non_music
from apps.shared.state.analysis_queue_ids import ITEM_PENDING, ITEM_RUNNING, USER_BATCH_IDS
from apps.shared.state.locations import bulk_local_audio_paths

from . import display, findings, groups, jev_store, library_tags
from .pipeline_context import _bind_legacy, searchable_ids
from .pipeline_types import SKIP_GENRE_JOB_ACTIVE, SKIP_HAS_CHOSEN_GENRE


# --------------------------------------------------------------- selection
def eligible_ids(conn: sqlite3.Connection, *, master_path: Path | None = None) -> list[str]:
    """Live music tracks whose audio is on this machine (the honest ``present`` denominator).

    Non-music (LIBM-178, :mod:`apps.shared.non_music`) is left out exactly as the
    Library hides it: a rekordbox sampler path, or a sample genre as tagged
    (a library edit, then rekordbox, then the imported file tag).
    """
    live = jev_store.live_track_ids(conn)
    paths = {sid: p for sid, p in bulk_local_audio_paths(conn, live).items() if p is not None}
    present = sorted(paths)
    fields = library_tags.field_genres(conn, present)
    rekordbox = library_tags.rekordbox_genres(conn, present, master_path or rb_config.MASTER_PLAIN_DB)

    def tagged(sid: str) -> str | None:
        user, imported = fields.get(sid, (None, None))
        return user or rekordbox.get(sid) or imported

    return [sid for sid in present if not is_non_music(SimpleNamespace(file_path=str(paths[sid]), genre=tagged(sid)))]


def _active_genre_jobs(conn: sqlite3.Connection) -> set[str]:
    batch_id = USER_BATCH_IDS["genre"]
    return {
        str(r[0])
        for r in conn.execute(
            "SELECT stable_id FROM analysis_queue_item WHERE batch_id = ? AND lane = 'genre' AND state IN (?, ?)",
            (batch_id, ITEM_PENDING, ITEM_RUNNING),
        )
    }


def attention_infer_ids(
    conn: sqlite3.Connection,
    stable_ids: Sequence[str],
    *,
    master_path: Path | None = None,
) -> list[str]:
    """Live ids that need a genre infer job when selected or loaded on /performance."""
    ids = list(dict.fromkeys(stable_ids))
    if not ids:
        return []
    chosen_map = display.chosen_for_stable_ids(conn, ids, master_path=master_path)
    searchable = set(searchable_ids(conn, ids))
    missing = set(missing_fused_ids(conn, ids))
    active = _active_genre_jobs(conn)
    return [
        sid for sid in ids if chosen_map.get(sid) is None and sid in searchable and sid in missing and sid not in active
    ]


def genre_attention_skip_reason(
    conn: sqlite3.Connection,
    stable_id: str,
    *,
    master_path: Path | None = None,
) -> str | None:
    """Why a genre enqueue must not run for attention, or None when it may."""
    chosen = display.chosen_for_stable_ids(conn, [stable_id], master_path=master_path).get(stable_id)
    if chosen is not None:
        return SKIP_HAS_CHOSEN_GENRE
    if stable_id in _active_genre_jobs(conn):
        return SKIP_GENRE_JOB_ACTIVE
    return None


def missing_fused_ids(conn: sqlite3.Connection, candidates: Iterable[str]) -> list[str]:
    """Candidates whose duplicate group has no complete ``odj-fused`` finding, one per group.

    Complete is ``ok`` WITH a request digest: an unknown fused finding (both
    calls failed) and a degraded one (one call failed, stored without a digest)
    do not count, so "infer everything untagged" picks the track up again.

    GENRE-08: a finding on ANY copy covers the group, and only the first
    candidate of a group is returned, so duplicates are never queued twice.
    """
    findings.ensure_schema(conn)
    _bind_legacy(conn)
    grp = groups.load(conn)
    # A finding made for a holder's OLD name covers nothing: its group is asked again.
    have = [
        sid
        for sid, rows in findings.findings_for(conn, providers=[findings.PROVIDER_FUSED]).items()
        if any(
            f.status == findings.STATUS_OK and f.request_digest is not None and groups.describes_holder(f, grp)
            for f in rows
        )
    ]
    covered = {grp.key(sid) for sid in have}
    return grp.first_per_group(sid for sid in candidates if grp.key(sid) not in covered)
