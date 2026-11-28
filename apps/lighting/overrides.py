"""Operator overrides applied to fixture states after looks and effects (#9893).

Pure. Blackout wins over everything and sends every intensity to 0; otherwise the
master dimmer scales every intensity, a colour override replaces every rgb, and a
strobe override replaces every strobe rate. Pan, tilt and white are never touched.
Values are checked when the overrides are built, so a bad one fails at the operator's
input rather than mid-show.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace

from apps.lighting.render_dmx import RGB, FixtureState


@dataclass(frozen=True)
class Overrides:
    """What the operator has forced on top of the show."""

    blackout: bool = False
    master_dimmer: float = 1.0
    colour: RGB | None = None
    strobe_hz: float | None = None

    def __post_init__(self) -> None:
        dimmer = self.master_dimmer
        if not isinstance(dimmer, int | float) or not math.isfinite(dimmer) or not 0.0 <= dimmer <= 1.0:
            raise ValueError(f"master_dimmer must be a finite number in 0..1, got {dimmer!r}")
        if self.colour is not None and (
            len(self.colour) != 3 or any(not isinstance(c, int) or not 0 <= c <= 255 for c in self.colour)
        ):
            raise ValueError(f"colour must be three integers in 0..255, got {self.colour!r}")
        hz = self.strobe_hz
        if hz is not None and (not isinstance(hz, int | float) or not math.isfinite(hz) or hz < 0):
            raise ValueError(f"strobe_hz must be a finite number >= 0 or None, got {hz!r}")


def apply_overrides(states: Mapping[str, FixtureState], overrides: Overrides) -> dict[str, FixtureState]:
    """Each fixture's state with ``overrides`` applied; ``states`` is not changed."""
    out: dict[str, FixtureState] = {}
    for fixture_id, state in states.items():
        intensity = 0.0 if overrides.blackout else state.intensity * overrides.master_dimmer
        rgb = state.rgb if overrides.colour is None else tuple(overrides.colour)
        strobe = state.strobe_hz if overrides.strobe_hz is None else overrides.strobe_hz
        out[fixture_id] = replace(state, intensity=intensity, rgb=rgb, strobe_hz=strobe)
    return out
