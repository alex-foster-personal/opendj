"""Fill DMX universes from a patch and per-fixture states (#9893).

Pure: the last step of a frame renders every patched fixture through its profile
mode and places the bytes at its patch address. A patched fixture with no state is
rendered dark, so a fixture the show forgot never holds its previous output; a state
for a fixture that is not patched is a caller error and raises.
"""

from __future__ import annotations

from collections.abc import Mapping

from apps.lighting.fixtures.profile import FixtureProfile
from apps.lighting.patch import Patch
from apps.lighting.render_dmx import FixtureState, render_dmx
from apps.lighting.universe import Universe

DARK = FixtureState(intensity=0.0)


def fill_universes(
    states: Mapping[str, FixtureState],
    patch: Patch,
    profiles: Mapping[str, FixtureProfile],
) -> dict[int, Universe]:
    """One :class:`Universe` per universe number the patch uses, keyed by number."""
    patched = {fixture.id for fixture in patch.fixtures}
    unknown = sorted(set(states) - patched)
    if unknown:
        raise KeyError(f"states name fixtures not in patch {patch.name!r}: {unknown}")
    universes: dict[int, Universe] = {}
    for fixture in patch.fixtures:
        mode = profiles[fixture.profile_id].mode(fixture.mode)
        rendered = render_dmx(states.get(fixture.id, DARK), mode)
        universe = universes.setdefault(fixture.universe, Universe(fixture.universe))
        for offset, value in enumerate(rendered):
            universe.set(fixture.address + offset, value)
    return universes
