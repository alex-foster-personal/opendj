"""USB verify report types."""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

VolumeUuidLookup = Callable[[Path], "str | None"]
"""Answer the volume UUID mounted at a path, or None when it cannot be read."""


class FileStatus(enum.Enum):
    OK = "ok"
    MISSING = "missing"
    EXTRA = "extra"
    CORRUPTED = "corrupted"
    RENAMED = "renamed"


@dataclass(slots=True, frozen=True)
class FileReport:
    status: FileStatus
    stable_id: str | None
    expected_path: str | None  # drive-relative (posix)
    actual_path: str | None  # drive-relative (posix)
    expected_hash: str | None
    actual_hash: str | None
    note: str = ""


@dataclass(slots=True)
class VerifyReport:
    profile_name: str
    drive_root: Path
    drive_uuid: str | None  # Volume UUID verified (uppercase, no ``vol:``); None when unreadable.
    files: list[FileReport] = field(default_factory=list)
    ok: int = 0
    missing: int = 0
    extra: int = 0
    corrupted: int = 0
    renamed: int = 0
    playlists_ok: int = 0
    playlists_broken: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0

    def drift_count(self) -> int:
        return self.missing + self.extra + self.corrupted + self.renamed
