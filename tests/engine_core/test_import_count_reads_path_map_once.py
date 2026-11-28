"""PERF-RB-01: the setup import's analysis count reads the path map once, not once per row.

``_count_resolvable_analyses`` resolves every linked ``djmdContent`` row's
``AnalysisDataPath``. Each resolve used to reload and re-validate
``path-map.json`` (about 2.53 ms a row, about 40 s on a 16,082-track library).

[if] the count runs over 25 linked rows that each have an ``AnalysisDataPath`` [then] it loads the path map at most once, [else stop].
[if] the one-load count is compared with the per-row resolve it replaced [then] ``with_analysis_path`` and ``resolvable`` are the same, [else stop].

Regression one-liners:
  - if _count_resolvable_analyses over 25 linked rows loads the path map more than once then broken
  - if the one-load count changes with_analysis_path or resolvable then broken
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.engine_core.setup import detect, importer
from apps.shared import platform_paths

pytestmark = pytest.mark.requirement("PERF-RB-01")

ROWS_WITH_PATH = 25
RESOLVABLE = 15


def _count_default_map_loads(monkeypatch: pytest.MonkeyPatch) -> list[Path | None]:
    """Record every path-map load, whoever makes it."""
    loads: list[Path | None] = []
    real_load = platform_paths.load_path_map

    def counting_load(data_dir: Path | None = None) -> platform_paths.PathMap:
        loads.append(data_dir)
        return real_load(data_dir)

    monkeypatch.setattr(platform_paths, "load_path_map", counting_load)
    return loads


def _seed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Build a state.db with 26 rekordbox links and a djmdContent with 25 analysis paths, 15 on disk."""
    data_dir = tmp_path / "data"
    monkeypatch.delenv("MDT_PATH_MAP", raising=False)
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(platform_paths, "DATA_DIR", data_dir)

    state_db = data_dir / "state" / detect.STATE_DB_NAME
    state_db.parent.mkdir(parents=True)
    with sqlite3.connect(state_db) as conn:
        conn.execute("CREATE TABLE track_vendor_ids (vendor TEXT, vendor_id TEXT)")
        conn.executemany(
            "INSERT INTO track_vendor_ids VALUES (?, ?)",
            [("rekordbox", str(i)) for i in range(ROWS_WITH_PATH + 1)],
        )
    conn.close()

    anlz_root = tmp_path / "share" / "PIONEER" / "USBANLZ"
    rows: list[tuple[str, str | None]] = []
    for i in range(ROWS_WITH_PATH):
        analysis = anlz_root / f"{i:03d}" / "ANLZ0000.DAT"
        if i < RESOLVABLE:
            analysis.parent.mkdir(parents=True)
            analysis.write_bytes(b"PMAI")
        rows.append((str(i), str(analysis)))
    rows.append((str(ROWS_WITH_PATH), None))
    rows.extend([("unlinked-a", str(anlz_root / "000" / "ANLZ0000.DAT")), ("unlinked-b", None)])

    plain = tmp_path / "plain.db"
    with sqlite3.connect(plain) as conn:
        conn.execute("CREATE TABLE djmdContent (ID TEXT, AnalysisDataPath TEXT)")
        conn.executemany("INSERT INTO djmdContent VALUES (?, ?)", rows)
    conn.close()
    return data_dir, plain


def _count_the_per_row_way(data_dir: Path, plain: Path) -> dict[str, int]:
    """The count as it was before the fix: one default-map resolve per row."""
    with sqlite3.connect(data_dir / "state" / detect.STATE_DB_NAME) as conn:
        vendor_ids = {
            str(r[0]) for r in conn.execute("SELECT vendor_id FROM track_vendor_ids WHERE vendor = 'rekordbox'")
        }
    conn.close()
    with sqlite3.connect(plain) as conn:
        rows = conn.execute("SELECT ID, AnalysisDataPath FROM djmdContent").fetchall()
    conn.close()
    with_path = 0
    resolvable = 0
    for content_id, analysis_path in rows:
        if str(content_id) not in vendor_ids or not analysis_path:
            continue
        with_path += 1
        mapped = platform_paths.resolve_asset_path(str(analysis_path))
        if mapped.resolved is not None and mapped.resolved.parent.is_dir():
            resolvable += 1
    return {"rekordbox_linked": len(vendor_ids), "with_analysis_path": with_path, "resolvable": resolvable}


def test_count_loads_the_path_map_at_most_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the count resolves 25 linked analysis paths [then] the path map loads once, [else stop]."""
    data_dir, plain = _seed(tmp_path, monkeypatch)
    loads = _count_default_map_loads(monkeypatch)

    counts = importer._count_resolvable_analyses(data_dir, plain)

    assert counts["with_analysis_path"] == ROWS_WITH_PATH
    assert len(loads) <= 1, f"{len(loads)} path-map loads in one analysis count"


def test_count_matches_the_per_row_resolve_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the one-load count is compared with the per-row resolve [then] every count is the same, [else stop]."""
    data_dir, plain = _seed(tmp_path, monkeypatch)

    counts = importer._count_resolvable_analyses(data_dir, plain)

    expected = {"rekordbox_linked": ROWS_WITH_PATH + 1, "with_analysis_path": ROWS_WITH_PATH, "resolvable": RESOLVABLE}
    assert counts == expected
    assert counts == _count_the_per_row_way(data_dir, plain)
