"""A timed-out batch yields to other tracks under the grid-before-waveform order.

NATIVE-29 put waveform after beatgrid and key. NATIVE-33 says a batch whose
lane call timed out never holds the rest of an import. Together they left a
gap: the batch that just timed out on beatgrid still lacked waveform, so its
waveform was the very next run, on the same files that had just cost a full
timeout.

Regression lines:
  - if a timed-out batch gets another lane before the other tracks' quick lanes then broken
  - if a set-aside batch never gets its remaining lanes then broken
  - if a set-aside batch waits behind its own solo retries when nothing else is pending then broken
  - if a library with no timeout leaves the grid-before-waveform order then broken

[if] a set-aside batch runs any lane while another track has a quick lane pending [then] fail, [else stop].
"""
from __future__ import annotations

import pytest

from apps.webui.server import ahead_analysis as aa
from tests.health_lights.test_ahead_analysis import World, _run_to_green

pytestmark = [pytest.mark.requirement("NATIVE-29"), pytest.mark.requirement("NATIVE-33")]

TIMEOUT = f"queue call timed out after {aa.QUEUE_TIMEOUT_S:g} s"


def _world(tracks: list[str], slow: set[str]) -> World:
    """A folder-only library where a beatgrid run holding a ``slow`` track times out."""
    world = World(list(tracks))
    world.strips = set(world.present)

    def run_lane(name: str, _backend: str, ids: list[str]) -> dict[str, str]:
        world.lane_runs.append((name, list(ids)))
        if name == "beatgrid" and slow & set(ids):
            return dict.fromkeys(ids, TIMEOUT)
        world.done[name].update(ids)
        return {}

    world.run_lane = run_lane  # type: ignore[method-assign]
    return world


def test_the_lane_order_under_test_is_grid_before_waveform() -> None:
    """The control: these tests mean nothing if waveform still ran before beatgrid."""
    lanes = [lane for lane, _backend in aa.LANE_ORDER]
    assert lanes.index("beatgrid") < lanes.index("waveform")
    assert lanes.index("key") < lanes.index("waveform")


def test_a_timed_out_batch_waits_for_the_other_tracks_quick_lanes() -> None:
    """[if] batch 1 times out on beatgrid [then] its waveform runs after every other track's, [else stop]."""
    tracks = [f"t{i:02d}" for i in range(15)]
    first, rest = tracks[: aa.LANE_CHUNK], tracks[aa.LANE_CHUNK :]
    world = _world(tracks, set(first))
    _run_to_green(world.drain())
    runs = world.lane_runs
    timed_out = runs.index(("beatgrid", first))
    own_waveform = runs.index(("waveform", first))
    between = runs[timed_out + 1 : own_waveform]
    assert between, "if the timed-out batch gets its waveform as the very next run then broken"
    assert all(not set(ids) & set(first) for _lane, ids in between), (
        "if a timed-out batch gets another lane before the other tracks' quick lanes then broken"
    )
    for quick in ("loudness", "waveform"):
        covered = {sid for lane, ids in between if lane == quick for sid in ids}
        assert covered == set(rest), f"if the set-aside batch runs while {quick} is pending elsewhere then broken"
    assert world.done["waveform"] == set(tracks), "if a set-aside batch never gets its remaining lanes then broken"


def test_a_library_of_only_set_aside_tracks_still_gets_its_other_lanes() -> None:
    """The overshoot control: with nothing else pending, the deferral lets go at once."""
    tracks = [f"t{i:02d}" for i in range(aa.LANE_CHUNK)]
    world = _world(tracks, set(tracks))
    drain = world.drain()
    _run_to_green(drain)
    runs = world.lane_runs
    timed_out = runs.index(("beatgrid", tracks))
    assert runs[timed_out + 1] == ("waveform", tracks), (
        "if a set-aside batch waits behind its own solo retries when nothing else is pending then broken"
    )
    cov = drain.refresh_coverage()["lanes"]
    assert cov["waveform"]["done"] == len(tracks) and cov["waveform"]["missing"] == 0
    assert cov["beatgrid"]["failed"] == len(tracks), "each track still fails beatgrid by name, once"
    assert world.done["key"] == set(tracks), "if a terminal beatgrid timeout strands key then broken"


def test_a_library_with_no_timeout_keeps_grid_before_waveform() -> None:
    """[if] nothing times out [then] each batch runs loudness, beatgrid, key, waveform, [else stop]."""
    tracks = [f"t{i:02d}" for i in range(2 * aa.LANE_CHUNK)]
    world = _world(tracks, set())
    _run_to_green(world.drain())
    first, second = tracks[: aa.LANE_CHUNK], tracks[aa.LANE_CHUNK :]
    assert world.lane_runs == [
        (lane, batch) for batch in (first, second) for lane in ("loudness", "beatgrid", "key", "waveform")
    ]
