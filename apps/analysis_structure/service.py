"""``StructureService`` implementation: delegates to the existing functions, no logic of its own.

-Claude
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import cached_structure, serve
from .contract import OwnFastStructure, validate_stable_id


class LocalStructureService:
    """In-process ``StructureService`` over this package's own modules."""

    def merge_own_phrases(
        self, payload: dict[str, Any], stable_id: str, data_dir: Path, *, source: str, share: bool = False
    ) -> dict[str, Any]:
        return serve.merge_own_phrases(payload, stable_id, data_dir, source=source, share=share)

    def read_cached_own_fast(self, stable_id: str, data_dir: Path) -> OwnFastStructure | None:
        validate_stable_id(stable_id)
        return cached_structure.read_cached_own_fast(stable_id, data_dir)


__all__ = ["LocalStructureService"]
