from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

# ----------------------------------------------------------------- constants

DEFAULT_MAP_PATH: Path = Path(__file__).resolve().parent / "flx4_expected_map.json"
DEFAULT_PORT_NEEDLE: str = "DDJ-FLX4"

# 0xF8 and above is system realtime (clock, start, stop, active sensing). The
# FLX4 emits clock continuously, which would drown every other line.
REALTIME_STATUS_FLOOR: int = 0xF8

# A continuous control is sampled for a window rather than a single message so
# a 14-bit control shows BOTH its MSB and LSB CC numbers in one step.
CC_WINDOW_S: float = 0.4
# A note step ends on its release; this bounds the wait when the release never
# lands (wrong control pressed, or a latching switch).
NOTE_RELEASE_TIMEOUT_S: float = 2.0
POLL_INTERVAL_S: float = 0.02

# One table rather than three sets plus a branch: the walk's whole keyboard
# contract is then readable in four lines and cannot drift between them.
KEY_ACTIONS: Mapping[str, str] = {
    "q": "quit",
    "Q": "quit",
    "b": "back",
    "B": "back",
    "s": "skip",
    "S": "skip",
    "\n": "skip",
    "\r": "skip",
}

VERDICT_MATCH: str = "match"
VERDICT_MISMATCH: str = "mismatch"
VERDICT_SKIPPED: str = "skipped"


# ---------------------------------------------------------------- data model


@dataclass(frozen=True)
class Decoded:
    """One decoded channel-voice message. ``channel`` is 1-based, as the map is."""

    status: int
    kind: str
    channel: int
    code: int
    value: int


@dataclass(frozen=True)
class ExpectedControl:
    """One row of the expected map."""

    id: str
    name: str
    fig: str
    section: str
    deck: int | None
    shift: bool
    ch: int
    kind: str
    code: int
    status: int


@dataclass(frozen=True)
class ExpectedMap:
    """The expected map plus its provenance and a (status, code) reverse index."""

    path: Path
    sha256: str
    device: str
    controls: tuple[ExpectedControl, ...]
    index: Mapping[tuple[int, int], ExpectedControl]


@dataclass(frozen=True)
class DiffRow:
    control_id: str
    expected_text: str
    observed_text: str
    verdict: str


@dataclass(frozen=True)
class DiffReport:
    rows: tuple[DiffRow, ...]
    match: int
    mismatch: int
    skipped: int
    not_attempted: int
    extras: tuple[tuple[int, int], ...]

    @property
    def summary_line(self) -> str:
        return (
            f"match {self.match} / mismatch {self.mismatch} / "
            f"skipped {self.skipped} / not-attempted {self.not_attempted}"
        )
