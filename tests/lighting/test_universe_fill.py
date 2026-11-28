"""Tests for :mod:`apps.lighting.universe_fill`, patch plus states into DMX universes."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.lighting.fixtures import load_profile
from apps.lighting.patch import Patch, PatchedFixture, StagePosition
from apps.lighting.render_dmx import FixtureState, render_dmx
from apps.lighting.universe_fill import fill_universes

GENERIC = Path(__file__).resolve().parents[2] / "apps" / "lighting" / "fixtures" / "generic"
PROFILES = {pid: load_profile(GENERIC / f"{pid}.json") for pid in ("generic-rgb", "generic-dimmer")}
RGB_MODE = PROFILES["generic-rgb"].mode("3ch")
DIMMER_MODE = PROFILES["generic-dimmer"].mode("1ch")


def _fixture(fixture_id: str, profile_id: str, mode: str, universe: int, address: int) -> PatchedFixture:
    return PatchedFixture(fixture_id, profile_id, mode, universe, address, (), StagePosition(0.0, 0.0))


PATCH = Patch(
    "test",
    (
        _fixture("rgb", "generic-rgb", "3ch", 0, 10),
        _fixture("dim", "generic-dimmer", "1ch", 1, 1),
    ),
)
STATES = {
    "rgb": FixtureState(intensity=0.5, rgb=(200, 100, 50)),
    "dim": FixtureState(intensity=0.75),
}


def _others_are_zero(frame: bytes, used: range) -> bool:
    return all(value == 0 for slot, value in enumerate(frame, start=1) if slot not in used)


def test_each_fixture_lands_at_its_address_and_the_rest_is_zero() -> None:
    """[if] an rgb fixture at universe 0 address 10 and a dimmer at universe 1 address 1 are filled [then] their slots equal render_dmx and the rest is 0, [else stop]."""
    universes = fill_universes(STATES, PATCH, PROFILES)
    assert sorted(universes) == [0, 1]
    frame0, frame1 = universes[0].frame(), universes[1].frame()
    assert frame0[9:12] == render_dmx(STATES["rgb"], RGB_MODE)
    assert frame1[0:1] == render_dmx(STATES["dim"], DIMMER_MODE)
    assert any(frame0[9:12]) and any(frame1[0:1]), "fixture states must render non-dark"
    assert _others_are_zero(frame0, range(10, 13))
    assert _others_are_zero(frame1, range(1, 2))


def test_a_fixture_with_no_state_renders_dark() -> None:
    """[if] a patched fixture has no entry in states [then] its slots are rendered from FixtureState(intensity=0.0), [else stop]."""
    universes = fill_universes({"rgb": STATES["rgb"]}, PATCH, PROFILES)
    assert universes[1].frame()[0:1] == render_dmx(FixtureState(intensity=0.0), DIMMER_MODE)


def test_filling_twice_gives_identical_frames() -> None:
    """[if] the same states and patch are filled twice [then] each universe's 512 bytes are identical, [else stop]."""
    first = fill_universes(STATES, PATCH, PROFILES)
    second = fill_universes(STATES, PATCH, PROFILES)
    assert {n: u.frame() for n, u in first.items()} == {n: u.frame() for n, u in second.items()}
    assert all(len(u.frame()) == 512 for u in first.values())


def test_a_state_for_an_unpatched_fixture_is_refused() -> None:
    """[if] states name a fixture the patch does not hold [then] KeyError names it, [else stop]."""
    with pytest.raises(KeyError, match="ghost"):
        fill_universes({"ghost": FixtureState()}, PATCH, PROFILES)
