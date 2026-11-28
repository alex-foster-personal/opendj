"""Tests for :mod:`apps.lighting.overrides`, the operator overrides apply step."""

from __future__ import annotations

import math

import pytest

from apps.lighting.overrides import Overrides, apply_overrides
from apps.lighting.render_dmx import FixtureState

STATES = {
    "par-1": FixtureState(intensity=1.0, rgb=(10, 20, 30), pan_deg=90.0, tilt_deg=45.0),
    "par-2": FixtureState(intensity=0.6, rgb=(0, 255, 0), strobe_hz=4.0, pan_deg=-30.0, tilt_deg=10.0),
    "wash": FixtureState(intensity=0.25, rgb=(255, 255, 255)),
}


def test_blackout_sends_every_intensity_to_zero() -> None:
    """[if] blackout is on [then] every returned state has intensity 0 whatever its intensity, colour or the dimmer, [else stop]."""
    out = apply_overrides(STATES, Overrides(blackout=True, master_dimmer=1.0, colour=(255, 0, 0)))
    assert set(out) == set(STATES)
    assert all(state.intensity == 0 for state in out.values())


def test_dimmer_halves_intensity_and_colour_replaces_rgb_only() -> None:
    """[if] master_dimmer is 0.5 and colour is red [then] every intensity is half, every rgb is red and pan and tilt are kept, [else stop]."""
    out = apply_overrides(STATES, Overrides(master_dimmer=0.5, colour=(255, 0, 0)))
    for fixture_id, before in STATES.items():
        after = out[fixture_id]
        assert after.intensity == before.intensity / 2
        assert after.rgb == (255, 0, 0)
        assert (after.pan_deg, after.tilt_deg) == (before.pan_deg, before.tilt_deg)
    assert STATES["par-1"].rgb == (10, 20, 30), "the input mapping is not changed"


@pytest.mark.parametrize("dimmer", [-0.1, 1.5, math.nan, math.inf])
def test_dimmer_outside_range_or_not_finite_is_refused(dimmer: float) -> None:
    """[if] master_dimmer is outside 0..1 or not finite [then] building Overrides raises ValueError naming the field, [else stop]."""
    with pytest.raises(ValueError, match="master_dimmer"):
        Overrides(master_dimmer=dimmer)
