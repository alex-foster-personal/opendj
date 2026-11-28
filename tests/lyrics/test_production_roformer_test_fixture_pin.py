"""Guards STEMS-14867: lyrics and cloudsync tests pin RoFormer roots to production."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from apps.stems.artifacts import PRODUCTION_ROFORMER_STEMS_DIR

_REPO = Path(__file__).resolve().parents[2]
_PINNED = (
    _REPO / "tests/lyrics/test_stems_sync.py",
    _REPO / "tests/lyrics/test_stems_sync_without_scripts.py",
    _REPO / "tests/lyrics/test_register_stems.py",
    _REPO / "tests/cloudsync/test_publish_verify_barrier.py",
    _REPO / "tests/webui/test_ingest_routes.py",
)


def _literal_spike_paths(path: Path) -> list[int]:
    """Lines that still embed the spike folder name as a string literal."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == PRODUCTION_ROFORMER_STEMS_DIR.name:
            lines.append(node.lineno)
    return sorted(set(lines))


@pytest.mark.requirement("STEMS-14867")
def test_pinned_modules_do_not_hardcode_spike_folder_name() -> None:
    """[if] pinned tests still literal-name stems-roformer-spike [then] fail, [else stop]."""
    offenders: dict[str, list[int]] = {}
    for path in _PINNED:
        hits = _literal_spike_paths(path)
        if hits:
            offenders[str(path.relative_to(_REPO))] = hits
    assert offenders == {}, offenders


@pytest.mark.requirement("STEMS-14867")
def test_pinned_modules_do_not_store_roformer2_under_demucs_stems() -> None:
    """[if] pinned tests write roformer2 bundles under state/stems [then] fail, [else stop]."""
    offenders: list[str] = []
    for path in _PINNED:
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if "roformer2" not in line:
                continue
            window = "\n".join(lines[max(0, i - 12) : i + 2])
            if '"state" / "stems"' in window and PRODUCTION_ROFORMER_STEMS_DIR.name not in window:
                offenders.append(f"{path.relative_to(_REPO)}:{i + 1}")
    assert offenders == [], offenders
