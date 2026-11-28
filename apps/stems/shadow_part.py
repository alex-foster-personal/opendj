"""Resolve one validated stem part path for shadow deck clock-lock (issue #15198)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from apps.stems.artifacts import (
    DEFAULT_STEMS_DIR,
    StemArtifactError,
    StemBundleNotFoundError,
    StemPart,
    load_stem_bundle,
)

__all__ = [
    "StemArtifactError",
    "StemBundleNotFoundError",
    "resolve_shadow_part_path",
]


def resolve_shadow_part_path(
    stable_id: str,
    part: str,
    *,
    stems_dir: Path = DEFAULT_STEMS_DIR,
    roots: Sequence[Path] | None = None,
) -> Path:
    """Return the on-disk artifact for ``part`` in the validated bundle for ``stable_id``.

    Refuses when the bundle is missing, invalid, or does not declare ``part``.
    Never synthesizes a path.
    """
    bundle = load_stem_bundle(stable_id, stems_dir=stems_dir, roots=roots)
    manifest_part = _cast_part(part)
    if manifest_part not in bundle.files:
        raise StemArtifactError(f"bundle for {stable_id!r} has no part {part!r}")
    return bundle.files[manifest_part]


def _cast_part(part: str) -> StemPart:
    allowed: tuple[str, ...] = ("vocals", "drums", "bass", "other", "instrumental")
    if part not in allowed:
        raise StemArtifactError(f"unsupported stem part: {part!r}")
    return part  # type: ignore[return-value]
