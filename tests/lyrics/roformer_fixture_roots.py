"""RoFormer on-disk fixture roots for lyrics tests (STEMS-14867)."""

from __future__ import annotations

from pathlib import Path

from apps.stems.artifacts import PRODUCTION_ROFORMER_STEMS_DIR


def production_roformer_state_root(data_dir: Path) -> Path:
    """On-disk RoFormer stem root for a test data dir (production folder name)."""
    return data_dir / "state" / PRODUCTION_ROFORMER_STEMS_DIR.name
