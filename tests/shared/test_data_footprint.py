"""The read-only disk footprint report names each data folder, its bytes and its writer.

[if] the footprint report runs over a temp data root [then] it lists each known folder with exact bytes, writer and regenerable flag and changes nothing, [else stop].
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from apps.shared.data_footprint import footprint
from scripts import data_footprint as data_footprint_script

pytestmark = pytest.mark.requirement("PLATFORM-15452")


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _data_root(tmp_path: Path) -> Path:
    root = tmp_path / "Application Support" / "com.opendj.desktop"
    _write(root / "state" / "state.db", 4096)
    _write(root / "state" / "stems" / "track-1" / "vocals.flac", 1000)
    _write(root / "state" / "stems" / "track-2" / "drums.flac", 2500)
    _write(root / "spotify" / "backups" / "state-20261101.db", 3000)
    _write(root / "logs" / "webui-2026-11-16.log", 120)
    _write(root / "logs" / "engine.log", 80)
    return root


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Every path under ``root`` with its size and mtime in nanoseconds."""
    seen: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            stat = (Path(dirpath) / name).stat()
            seen[str(Path(dirpath, name).relative_to(root))] = (stat.st_size, stat.st_mtime_ns)
    return seen


def test_each_known_folder_has_exact_bytes_writer_and_regenerable_flag(tmp_path: Path) -> None:
    """[if] a temp data root holds state/stems, state/state.db, spotify/backups and logs [then] each is listed with its exact bytes, a writer and a regenerable flag, [else stop]."""
    root = _data_root(tmp_path)
    by_name = {entry.name: entry for entry in footprint(root)}
    assert by_name["state_db"].bytes == 4096
    assert by_name["stems"].bytes == 3500
    assert by_name["spotify_backups"].bytes == 3000
    assert by_name["logs"].bytes == 200
    for name in ("state_db", "stems", "spotify_backups", "logs"):
        assert by_name[name].present is True
        assert by_name[name].writer
        assert by_name[name].path.startswith(str(root))
    assert by_name["state_db"].regenerable is False
    assert by_name["stems"].regenerable is False
    assert by_name["logs"].regenerable is True


def test_absent_satellites_are_listed_as_not_present_with_zero_bytes(tmp_path: Path) -> None:
    """[if] the diagnostics folder and the Electron profile are absent [then] each is listed with present false and 0 bytes, never an error, [else stop]."""
    root = _data_root(tmp_path)
    by_name = {entry.name: entry for entry in footprint(root)}
    for name in ("diagnostics", "electron_profile"):
        assert by_name[name].present is False
        assert by_name[name].bytes == 0
        assert by_name[name].writer


def test_the_report_changes_nothing_under_the_root(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the report and its script run [then] no file under the temp root is created, changed or deleted, [else stop]."""
    root = _data_root(tmp_path)
    before = _snapshot(tmp_path)
    footprint(root)
    assert data_footprint_script.main(["--data-root", str(root), "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert data_footprint_script.main(["--data-root", str(root)]) == 0
    assert _snapshot(tmp_path) == before
    assert {row["name"] for row in rows} >= {"state_db", "stems", "spotify_backups", "logs"}
