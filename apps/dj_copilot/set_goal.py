"""Structured goal grammar for PLAY IT (Phase 13, PLAY-02).

Phase 14 (voice) parses spoken English into this dataclass; Phase 13
only ships the dataclass + CLI surface.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any, Literal, get_args

_MIN_DURATION_MIN: int = 30
_MAX_DURATION_MIN: int = 240
_MIN_ENERGY: int = 1
_MAX_ENERGY: int = 10

#: The named energy arcs (spec 06 section 3 "Arc", issue #10409); peak_at is the original shape.
Arc = Literal["peak_at", "build", "plateau", "wave", "wind_down", "free"]
ARCS: tuple[str, ...] = get_args(Arc)
#: The wave arc swings this many energy points either side of the floor/ceiling midline...
WAVE_AMPLITUDE: int = 2
#: ...with one full swing every this many tracks.
WAVE_PERIOD_TRACKS: int = 5


def _normalize_pin_tuple(raw: tuple[str, ...] | list[str] | None) -> tuple[str, ...]:
    if not raw:
        return ()
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"pin must be str, got {item!r}")
        stripped = item.strip()
        if not stripped:
            raise ValueError("pin must not be empty")
        if "/" in stripped or "\\" in stripped or stripped.startswith("."):
            raise ValueError(f"pin must be stable_id, not path: {stripped!r}")
        out.append(stripped)
    if len(out) != len(set(out)):
        raise ValueError(f"duplicate pin in role: {out!r}")
    return tuple(out)


@dataclass(slots=True)
class SetGoal:
    """Six-knob description of a desired set shape plus optional track pins."""

    duration_min: int
    peak_at_min: int | None = None
    floor_energy: int = 3
    ceiling_energy: int = 9
    open_on_key: str | None = None
    close_on_energy: int | None = None
    peak_pins: tuple[str, ...] = ()
    opener_pins: tuple[str, ...] = ()
    closer_pin: str | None = None
    arc: Arc = "peak_at"

    def __post_init__(self) -> None:
        if self.arc not in ARCS:
            raise ValueError(f"arc must be one of {', '.join(ARCS)}, got {self.arc!r}")
        self._normalize_and_validate_pins()
        self._validate_duration_and_peak()
        self._validate_energy_bounds()
        self._validate_open_on_key()

    def _normalize_and_validate_pins(self) -> None:
        object.__setattr__(self, "peak_pins", _normalize_pin_tuple(self.peak_pins))
        object.__setattr__(self, "opener_pins", _normalize_pin_tuple(self.opener_pins))
        if self.closer_pin is not None:
            closer = self.closer_pin.strip()
            if not closer:
                raise ValueError("closer_pin must not be empty")
            if "/" in closer or "\\" in closer or closer.startswith("."):
                raise ValueError(f"closer_pin must be stable_id, not path: {closer!r}")
            object.__setattr__(self, "closer_pin", closer)
        overlap = set(self.peak_pins) & set(self.opener_pins)
        if self.closer_pin is not None:
            overlap |= set(self.peak_pins) & {self.closer_pin}
            overlap |= set(self.opener_pins) & {self.closer_pin}
        if overlap:
            raise ValueError(f"stable_id may appear in at most one pin role: {sorted(overlap)!r}")

    def _validate_duration_and_peak(self) -> None:
        if not isinstance(self.duration_min, int):
            raise ValueError(f"duration_min must be int, got {self.duration_min!r}")
        if not (_MIN_DURATION_MIN <= self.duration_min <= _MAX_DURATION_MIN):
            raise ValueError(f"duration_min {self.duration_min} outside [{_MIN_DURATION_MIN}, {_MAX_DURATION_MIN}]")
        if self.peak_at_min is not None:
            if not isinstance(self.peak_at_min, int):
                raise ValueError(f"peak_at_min must be int or None, got {self.peak_at_min!r}")
            if not (0 <= self.peak_at_min <= self.duration_min):
                raise ValueError(f"peak_at_min {self.peak_at_min} outside [0, duration_min={self.duration_min}]")

    def _validate_energy_bounds(self) -> None:
        for name, val in (
            ("floor_energy", self.floor_energy),
            ("ceiling_energy", self.ceiling_energy),
        ):
            if not isinstance(val, int):
                raise ValueError(f"{name} must be int, got {val!r}")
            if not (_MIN_ENERGY <= val <= _MAX_ENERGY):
                raise ValueError(f"{name} {val} outside [{_MIN_ENERGY}, {_MAX_ENERGY}]")
        if self.floor_energy > self.ceiling_energy:
            raise ValueError(f"floor_energy ({self.floor_energy}) must be <= ceiling_energy ({self.ceiling_energy})")
        if self.close_on_energy is not None:
            if not isinstance(self.close_on_energy, int):
                raise ValueError(f"close_on_energy must be int or None, got {self.close_on_energy!r}")
            if not (_MIN_ENERGY <= self.close_on_energy <= _MAX_ENERGY):
                raise ValueError(f"close_on_energy {self.close_on_energy} outside [{_MIN_ENERGY}, {_MAX_ENERGY}]")

    def _validate_open_on_key(self) -> None:
        if self.open_on_key is not None and not isinstance(self.open_on_key, str):
            raise ValueError(f"open_on_key must be str or None, got {self.open_on_key!r}")


def set_goal_to_dict(g: SetGoal) -> dict[str, Any]:
    return asdict(g)


def set_goal_from_dict(d: dict[str, Any]) -> SetGoal:
    peak_raw = d.get("peak_pins") or ()
    opener_raw = d.get("opener_pins") or ()
    closer = d.get("closer_pin")
    return SetGoal(
        duration_min=int(d["duration_min"]),
        peak_at_min=(None if d.get("peak_at_min") is None else int(d["peak_at_min"])),
        floor_energy=int(d.get("floor_energy", 3)),
        ceiling_energy=int(d.get("ceiling_energy", 9)),
        open_on_key=d.get("open_on_key"),
        close_on_energy=(None if d.get("close_on_energy") is None else int(d["close_on_energy"])),
        peak_pins=tuple(str(x) for x in peak_raw),
        opener_pins=tuple(str(x) for x in opener_raw),
        closer_pin=None if closer is None else str(closer),
        arc=d.get("arc", "peak_at"),
    )


def set_goal_to_json(g: SetGoal) -> str:
    return json.dumps(set_goal_to_dict(g), sort_keys=True, separators=(",", ":"))


def set_goal_from_json(s: str) -> SetGoal:
    return set_goal_from_dict(json.loads(s))
