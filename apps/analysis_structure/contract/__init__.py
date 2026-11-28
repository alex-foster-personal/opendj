"""Public contract of ``apps.analysis_structure`` (ADR-NEW-module-contracts).

Code outside the package reaches song structure only through this module (and,
for delivery layers, ``apps.analysis_structure.http``). It imports only stdlib,
pydantic and typing so importing it never pulls in the pipeline.

Outside code can merge own sections into an ``/anlz`` payload (STRUCT-02,
STRUCT-04), or read a bounded summary of cached own-fast sections for library
views (issue #15209). The payload stays a plain dict on the wire;
``OwnPhrasesStatus`` documents the ``own_phrases`` block that merge adds,
without changing what is served.

-Claude
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue

CONTRACT_VERSION = "analysis_structure/5"  # /5: cached own-fast structure summaries (#15209)

PhraseSourceLane = Literal["rbx", "own"]
"""The PARITY-02 phrase selection lane a request asks for."""

PHRASE_SOURCE_LANES: tuple[str, ...] = ("rbx", "own")

PhrasesSourceName = Literal["rekordbox", "own", "own-fast", "none"]
"""The ``phrases_source`` value a merged payload names."""


class OwnPhrasesStatus(BaseModel):
    """The ``own_phrases`` block: the sidecar's status, reported, never hidden."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: str
    reason: str | None = None
    abstain_reason: str | None = None
    producer: str | None = None
    producer_version: str | None = None


class OwnFastSectionSpan(BaseModel):
    """One retained own-fast boundary, measured on the track's zero-based grid."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    label: str
    start_bar: int = Field(ge=0)
    confidence: float | None = None
    uncertain: bool


class StructureMoment(BaseModel):
    """A moment derived from the retained section spans."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    kind: str
    bar: int = Field(ge=0)
    number: int | None = None
    fake: bool = False


class OwnFastStructure(BaseModel):
    """Validated, cache-only own-fast structure exposed by the package contract."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    source: Literal["own-fast"]
    spans: tuple[OwnFastSectionSpan, ...]
    moments: tuple[StructureMoment, ...]


MAX_STABLE_ID_LENGTH = 256


def validate_stable_id(stable_id: str) -> str:
    """Validate an opaque stable id before it is used to form a cache filename."""
    if not isinstance(stable_id, str) or not stable_id or len(stable_id) > MAX_STABLE_ID_LENGTH:
        raise ValueError("stable_id must be 1..256 characters")
    if stable_id in {".", ".."} or ".." in stable_id:
        raise ValueError("stable_id may not contain traversal segments")
    if any(char in stable_id for char in ("/", "\\", ":")):
        raise ValueError("stable_id may not contain path separators")
    if any(ord(char) < 32 or ord(char) == 127 for char in stable_id):
        raise ValueError("stable_id may not contain control characters")
    return stable_id


@runtime_checkable
class StructureService(Protocol):
    """The operations outside code uses on song structure today."""

    def merge_own_phrases(
        self, payload: dict[str, JsonValue], stable_id: str, data_dir: Path, *, source: str, share: bool = False
    ) -> dict[str, JsonValue]:
        """Return ``payload`` with ``phrases``/``phrases_source`` (and ``own_phrases``) merged.

        ``share`` is the request's audio audience; a share request never starts
        own-fast work, which reads only the local copy.

        Raises ``ValueError`` for a ``source`` outside ``PHRASE_SOURCE_LANES``.
        """
        ...

    def read_cached_own_fast(self, stable_id: str, data_dir: Path) -> OwnFastStructure | None:
        """Read cached own-fast structure without decoding, scheduling or validating current audio."""
        ...


__all__ = [
    "CONTRACT_VERSION",
    "MAX_STABLE_ID_LENGTH",
    "PHRASE_SOURCE_LANES",
    "OwnFastSectionSpan",
    "OwnFastStructure",
    "OwnPhrasesStatus",
    "PhraseSourceLane",
    "PhrasesSourceName",
    "StructureMoment",
    "StructureService",
    "validate_stable_id",
]
