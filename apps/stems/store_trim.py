"""Dry-run store trim measurement (issue #11537, epic #7760).

Builds a :class:`~apps.shared.state.trim_store.TrimReport` without writing the
store. Live deletion lands in sibling issues.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from pathlib import Path

from apps.shared.state.trim_store import (
    TrimCategory,
    TrimDenominator,
    TrimReport,
    category_order,
    format_trim_report,
)
from apps.stems.inventory import live_track_ids, stem_bundle_dirs
from apps.stems.recompress_classify import (
    ELIGIBLE,
    LOSSLESS_MEDIA_TYPES,
    plan,
    readonly_sqlite_uri,
    stem_roots_for,
)

_ACTIVE_LOG_NAMES = frozenset({"engine.log", "warning.jsonl"})


def _dir_bytes(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def _flac_reencode_category(data_dir: Path) -> TrimCategory:
    candidates = plan(data_dir)
    bundles = 0
    files = 0
    reclaimable = 0
    for candidate in candidates:
        if candidate.verdict != ELIGIBLE or candidate.source_path is None:
            continue
        source_size = candidate.source_path.stat().st_size
        try:
            from apps.stems.artifacts import StemArtifactError, load_stem_bundle

            bundle = load_stem_bundle(candidate.stable_id, roots=[candidate.root])
        except (StemArtifactError, FileNotFoundError, OSError, ValueError):
            continue
        if bundle.media_type not in LOSSLESS_MEDIA_TYPES:
            continue
        bundles += 1
        files += len(bundle.parts)
        reclaimable += max(0, candidate.bundle_bytes - source_size)
    return TrimCategory(
        key="flac_stem_reencode",
        label="FLAC stem re-encode",
        reclaimable_bytes=reclaimable,
        items=bundles,
        detail=f"{bundles} bundle(s), {files} file(s)",
    )


def _bundle_rows(data_dir: Path, live_ids: frozenset[str]) -> tuple[list[tuple[Path, str]], TrimDenominator]:
    roots = stem_roots_for(data_dir)
    rows = stem_bundle_dirs(roots)
    live_row = sum(1 for _root, sid in rows if sid in live_ids)
    return rows, TrimDenominator(live_row_bundles=live_row, stem_directories=len(rows))


def _keeper_root(locations: list[tuple[Path, str]]) -> Path:
    for root, _sid in locations:
        if root.name == "stems":
            return root
    return locations[0][0]


def _orphan_or_duplicate_category(
    rows: list[tuple[Path, str]],
    live_ids: frozenset[str],
) -> TrimCategory:
    grouped: dict[str, list[tuple[Path, str]]] = defaultdict(list)
    for root, stable_id in rows:
        grouped[stable_id].append((root, stable_id))

    reclaimable = 0
    items = 0
    for stable_id, locations in grouped.items():
        if len(locations) > 1 and stable_id in live_ids:
            keep = _keeper_root(locations)
            for root, sid in locations:
                if root == keep:
                    continue
                reclaimable += _dir_bytes(root / sid)
                items += 1
            continue
        if stable_id not in live_ids:
            for root, sid in locations:
                reclaimable += _dir_bytes(root / sid)
                items += 1
    return TrimCategory(
        key="orphan_or_duplicate_stem_bundles",
        label="orphan or duplicate-covered stem bundles",
        reclaimable_bytes=reclaimable,
        items=items,
    )


def _state_db_vacuum_category(db_path: Path) -> TrimCategory:
    if not db_path.is_file():
        return TrimCategory(
            key="state_db_vacuum",
            label="state.db vacuum",
            reclaimable_bytes=0,
            items=0,
            detail="no state.db",
        )
    wal_path = Path(f"{db_path}-wal")
    wal_bytes = wal_path.stat().st_size if wal_path.is_file() else 0
    connection = sqlite3.connect(readonly_sqlite_uri(db_path.resolve()), uri=True)
    try:
        page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
        freelist = int(connection.execute("PRAGMA freelist_count").fetchone()[0])
    finally:
        connection.close()
    reclaimable = page_size * freelist + wal_bytes
    detail = f"freelist {freelist} page(s), WAL {wal_bytes} byte(s)"
    return TrimCategory(
        key="state_db_vacuum",
        label="state.db vacuum",
        reclaimable_bytes=reclaimable,
        items=1 if reclaimable else 0,
        detail=detail,
    )


def _orphaned_anlz_cache_category(cache_dir: Path, live_ids: frozenset[str]) -> TrimCategory:
    if not cache_dir.is_dir():
        return TrimCategory(
            key="orphaned_anlz_cache",
            label="orphaned state/anlz-cache",
            reclaimable_bytes=0,
            items=0,
        )
    reclaimable = 0
    files = 0
    for path in sorted(cache_dir.glob("*.json")):
        if not path.is_file():
            continue
        if path.stem not in live_ids:
            reclaimable += path.stat().st_size
            files += 1
    return TrimCategory(
        key="orphaned_anlz_cache",
        label="orphaned state/anlz-cache",
        reclaimable_bytes=reclaimable,
        items=files,
        detail=f"{files} json file(s)",
    )


def _rotated_logs_category(logs_dir: Path) -> TrimCategory:
    if not logs_dir.is_dir():
        return TrimCategory(
            key="rotated_logs",
            label="rotated logs",
            reclaimable_bytes=0,
            items=0,
        )
    reclaimable = 0
    files = 0
    for path in sorted(logs_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.name in _ACTIVE_LOG_NAMES:
            continue
        reclaimable += path.stat().st_size
        files += 1
    return TrimCategory(
        key="rotated_logs",
        label="rotated logs",
        reclaimable_bytes=reclaimable,
        items=files,
    )


def build_trim_report(data_dir: Path) -> TrimReport:
    """Measure reclaimable bytes for every trim category; never writes."""
    db_path = data_dir / "state" / "state.db"
    live_ids = live_track_ids(db_path)
    rows, denominator = _bundle_rows(data_dir, live_ids)
    categories = (
        _flac_reencode_category(data_dir),
        _orphan_or_duplicate_category(rows, live_ids),
        _state_db_vacuum_category(db_path),
        _orphaned_anlz_cache_category(data_dir / "state" / "anlz-cache", live_ids),
        _rotated_logs_category(data_dir / "logs"),
    )
    by_key = {category.key: category for category in categories}
    ordered = tuple(by_key[key] for key in category_order())
    return TrimReport(data_dir=data_dir, denominator=denominator, categories=ordered)


def run_trim_cli(*, data_dir: Path, live: bool) -> int:
    if live:
        return 2
    import sys

    sys.stdout.write(format_trim_report(build_trim_report(data_dir)))
    return 0


__all__ = ["build_trim_report", "format_trim_report", "run_trim_cli"]
