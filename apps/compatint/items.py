"""Release-note items: one classified line of a captured vendor release-notes page."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ItemKind = Literal["feature", "fix", "uncertain"]


@dataclass(frozen=True, slots=True)
class NoteMeta:
    """Where a captured notes page came from: the provenance every item extracted from it carries."""

    release: str
    platform: str
    released_on: str | None
    primary_url: str
    captured_at: str
    content_sha256: str


@dataclass(frozen=True, slots=True)
class ReleaseNoteItem:
    """One notes line. ``kind`` is ``uncertain`` when no rule classifies it; ``uncertainty`` then says why."""

    kind: ItemKind
    text: str
    release: str
    platform: str
    released_on: str | None
    primary_url: str
    captured_at: str
    content_sha256: str
    uncertainty: str | None = None
