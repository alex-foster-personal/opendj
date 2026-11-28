"""Provenance fields for the recording bundle `manifest.json` (private-path-redacted section 6).

The builder takes explicit values; callers resolve app version, git SHA and engine
protocol version at their boundary so the output never claims what it cannot know.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Final

BUNDLE_VERSION: Final[int] = 1
#: Recorded when no git revision is known; never a guessed SHA.
UNKNOWN_GIT_SHA: Final[str] = "unknown"


class BundleProvenanceError(ValueError):
    """A provenance value cannot be written truthfully."""


@dataclass(frozen=True, slots=True)
class RuntimeProvenance:
    app_version: str
    git_sha: str | None
    engine_protocol_version: int


def _non_negative(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise BundleProvenanceError(f"{name} must be a number, got {value!r}")
    if not math.isfinite(value) or value < 0:
        raise BundleProvenanceError(f"{name} must be finite and non-negative, got {value!r}")


def build_bundle_provenance(
    runtime: RuntimeProvenance,
    *,
    sample_rate: int,
    channels: int,
    start_sample: int,
    duration_s: float,
) -> dict[str, Any]:
    """Return the manifest provenance fields; reject negative or non-finite audio values."""
    for name, value in (
        ("sample_rate", sample_rate),
        ("channels", channels),
        ("start_sample", start_sample),
        ("duration_s", duration_s),
    ):
        _non_negative(name, value)
    git_sha = (runtime.git_sha or "").strip() or UNKNOWN_GIT_SHA
    return {
        "bundle_version": BUNDLE_VERSION,
        "app_version": runtime.app_version,
        "git_sha": git_sha,
        "engine_protocol_version": runtime.engine_protocol_version,
        "sample_rate": sample_rate,
        "channels": channels,
        "start_sample": start_sample,
        "duration_s": duration_s,
    }
