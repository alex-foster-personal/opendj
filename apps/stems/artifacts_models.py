"""Stem bundle layout constants, manifest schema models, and stable-id validation."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from apps.shared.paths import STATE_DIR
from apps.shared.stable_id import is_safe_stable_id_segment
from apps.stems.artifact_types import StemArtifactError, WavMetadata

# MP3 encoder padding can shift frame counts slightly between parts; the deck
# mixes the overlap, never invented samples (same contract as register_stems).
FRAME_MISMATCH_TOL_S = 0.1

STEM_PARTS: tuple[str, str, str, str] = ("vocals", "drums", "bass", "other")
"""The complete standard Demucs 4-part output, in API presentation order."""

ROFORMER_PARTS: tuple[str, str] = ("vocals", "instrumental")
"""Mel-Band RoFormer's 2-part output, in API presentation order.

This is a DIFFERENT SPLIT, not a subset of the Demucs four: ``instrumental``
is everything that is not vocals, so it already contains the drums and bass
that Demucs would have separated. A deck driven by this layout can therefore
mute/solo VOCAL and INSTRUMENTAL truthfully, and CANNOT offer DRUMS at all --
there is no drums signal to gain to zero. The DRUMS control must render inert
for these bundles rather than silently doing nothing.
"""

STEM_LAYOUTS: dict[str, tuple[str, ...]] = {
    "demucs4": STEM_PARTS,
    "roformer2": ROFORMER_PARTS,
}

StemPart = Literal["vocals", "drums", "bass", "other", "instrumental"]
# The stable-id segment rule now lives in apps.shared.stable_id; see
# validate_stable_id below for why it had to move out of this module.
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MEDIA_TYPES: dict[str, str] = {
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".mp3": "audio/mpeg",
}
_STEM_SUFFIXES = set(_MEDIA_TYPES)

DEFAULT_STEMS_DIR = STATE_DIR / "stems"
PRODUCTION_ROFORMER_STEMS_DIR = STATE_DIR / "stems-roformer-spike"
"""Production RoFormer 2-part bundles (``roformer2`` layout).

The on-disk directory name still ends in ``-spike`` from the first farm pass;
promoting the tree is tracked on parent issue #5814. Kept as a SEPARATE root
rather than merged into ``stems/`` because the two stores are produced by
different models at different times and a stable_id can legitimately have a
bundle in both. Lookup order (see ``stem_roots``) decides which one a deck gets,
and keeping them apart means re-running either farm never overwrites the
other's output.
"""


def stems_accept_v2() -> bool:
    """Temporary farm-play toggle: accept schema v2 FLAC bundles (htdemucs_ft).

    Default ON so freshly landed farm artifacts are playable. Set
    ``MDT_STEMS_ACCEPT_V2=0`` to enforce strict v1 WAV-only again.
    """
    raw = os.getenv("MDT_STEMS_ACCEPT_V2", "1").strip().lower()
    return raw in {"1", "true", "yes", "on"}


class StemBundleNotFoundError(FileNotFoundError):
    """No precomputed bundle exists for the requested stable id."""


class DemucsModel(BaseModel):
    """The specific standard four-part Demucs model that produced a bundle."""

    model_config = ConfigDict(extra="forbid", strict=True)

    # Farm v2 also lands htdemucs_ft; keep the field a short non-empty name.
    name: Annotated[str, Field(min_length=1, max_length=64)]
    version: Annotated[str, Field(min_length=1, max_length=64)]


class StemSourceProvenance(BaseModel):
    """Immutable source identity recorded when the stems were generated."""

    model_config = ConfigDict(extra="forbid", strict=True)

    path: Annotated[str, Field(min_length=1, max_length=4096)]
    sha256: Annotated[str, Field(min_length=64, max_length=64)]

    @field_validator("path")
    @classmethod
    def require_non_blank_path(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("source.path must not be blank")
        return value

    @field_validator("sha256")
    @classmethod
    def require_sha256_hex(cls, value: str) -> str:
        if not _SHA256_RE.fullmatch(value):
            raise ValueError("source.sha256 must be exactly 64 hexadecimal characters")
        return value.lower()


class StemManifest(BaseModel):
    """Strict, versioned JSON manifest stored alongside one Demucs bundle."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1]
    stable_id: Annotated[str, Field(min_length=1, max_length=128)]
    model: DemucsModel
    source: StemSourceProvenance
    files: dict[StemPart, Annotated[str, Field(min_length=1, max_length=512)]]
    # Defaulted so every already-written v1 manifest on disk stays valid.
    layout: Literal["demucs4", "roformer2"] = "demucs4"

    @field_validator("stable_id")
    @classmethod
    def require_safe_stable_id(cls, value: str) -> str:
        validate_stable_id(value)
        return value

    @model_validator(mode="after")
    def require_exact_layout_parts(self) -> StemManifest:
        expected = STEM_LAYOUTS[self.layout]
        if set(self.files) != set(expected):
            raise ValueError(f"files must contain exactly {expected!r} for {self.layout}")
        if len(set(self.files.values())) != len(expected):
            raise ValueError("each stem part must declare a distinct file")
        return self


@dataclass(frozen=True)
class StemBundle:
    """A validated manifest, regular stem file paths, and shared metadata."""

    manifest: StemManifest
    files: dict[StemPart, Path]
    alignment: WavMetadata
    media_type: str = "audio/wav"
    layout: str = "demucs4"

    @property
    def parts(self) -> tuple[str, ...]:
        """The parts this bundle actually has -- NOT a fixed four."""
        return STEM_LAYOUTS[self.layout]


def validate_stable_id(stable_id: str) -> None:
    """Reject IDs that could select a different artifact directory.

    The rule itself moved to ``apps.shared.stable_id`` because the stems JOB
    has to apply the identical rule at enqueue time and cannot import this
    module without a domain->webui cycle. This stays as the raiser so every
    existing caller keeps catching ``StemArtifactError``.
    """
    if not is_safe_stable_id_segment(stable_id):
        raise StemArtifactError("stable_id must use 1-128 URL-safe identifier characters")
