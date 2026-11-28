"""Hidden shadow engine decks 5-8 (NAE-11978, issue #11153).

[if] a snapshot is taken with no shadow load [then] cargo exposes eight empty slots, [else stop].
[if] play/load/seek names deck 5-8 [then] cargo accepts them inaudible on master, [else stop].
[if] the mixer or wavestack renders [then] Python wire types keep live ids 1-4 only, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.sets.sources import opendj_wire
from apps.webui.server import models
from tests.rust_build_env import run_cargo_lib_tests

pytestmark = pytest.mark.requirement("NAE-11978")

AUDIO_ENGINE = Path(__file__).resolve().parents[2] / "apps" / "audio-engine"


def _cargo_test(name: str, module: str = "engine") -> None:
    # --exact matches the full test path, so name the module the test lives in.
    path = f"{module}::tests::{name}"
    done = run_cargo_lib_tests(AUDIO_ENGINE, (path,), exact=True)
    assert done.returncode == 0, done.stderr[-4000:]
    assert f"{path} ... ok" in done.stdout, done.stdout[-4000:]


@pytest.mark.requirement("NAE-11978")
def test_snapshot_exposes_eight_decks_with_empty_shadow_slots() -> None:
    """[if] a snapshot is taken with no shadow load [then] decks 5-8 are empty, [else stop]."""
    _cargo_test("snapshot_exposes_eight_decks_with_empty_shadow_slots")


@pytest.mark.requirement("NAE-11978")
def test_shadow_deck_commands_apply_on_protocol() -> None:
    """[if] play/load/seek names deck 5, 6, 7, or 8 [then] protocol accepts them, [else stop]."""
    _cargo_test("shadow_deck_commands_apply_but_stay_inaudible_on_the_master")


@pytest.mark.requirement("NAE-16161")
def test_shadow_clock_lock_starts_at_parent_position() -> None:
    """[if] parent at 20s [then] shadow_start lands shadow at 20s, [else stop]."""
    _cargo_test("shadow_clock_lock_starts_at_parent_position")


@pytest.mark.requirement("NAE-16161")
def test_shadow_clock_lock_parent_tempo_updates_shadow() -> None:
    """[if] parent tempo changes [then] locked shadow tempo matches, [else stop]."""
    _cargo_test("shadow_clock_lock_parent_tempo_updates_shadow")


@pytest.mark.requirement("NAE-16161")
def test_shadow_clock_lock_parent_seek_moves_shadow() -> None:
    """[if] parent seeks [then] locked shadow playhead follows, [else stop]."""
    _cargo_test("shadow_clock_lock_parent_seek_moves_shadow")


@pytest.mark.requirement("NAE-16161")
def test_shadow_clock_lock_parent_unload_clears_shadow() -> None:
    """[if] parent unloads [then] shadow unloads, [else stop]."""
    _cargo_test("shadow_clock_lock_parent_unload_clears_shadow")


@pytest.mark.requirement("NAE-16161")
def test_shadow_clock_lock_shadow_tempo_drops_lock() -> None:
    """[if] tempo hits a locked shadow [then] shadow unloads, [else stop]."""
    _cargo_test("shadow_clock_lock_shadow_tempo_drops_lock")


@pytest.mark.requirement("NAE-16161")
def test_shadow_clock_lock_render_keeps_shadow_stretcher_warm() -> None:
    """[if] per-block shadow sync re-primes an in-step shadow stretcher [then] broken, [else stop]."""
    _cargo_test("shadow_clock_lock_render_keeps_shadow_stretcher_warm")


@pytest.mark.requirement("NAE-16161")
def test_follow_parent_clock_keeps_stretcher_warm_while_in_step() -> None:
    """[if] follow_parent_clock re-primes the stretcher while in step [then] broken, [else stop]."""
    _cargo_test("follow_parent_clock_keeps_stretcher_warm_while_in_step", module="shadow_lock")


@pytest.mark.requirement("NAE-16161")
def test_follow_parent_clock_hard_seeks_on_a_discontinuity() -> None:
    """[if] a parent seek leaves the shadow behind or warm [then] broken, [else stop]."""
    _cargo_test("follow_parent_clock_hard_seeks_on_a_discontinuity", module="shadow_lock")


@pytest.mark.requirement("NAE-11978")
def test_models_keep_mixer_on_live_decks_only() -> None:
    """[if] the mixer or wavestack renders [then] only live deck ids 1-4 are exposed, [else stop]."""
    assert models.LIVE_DECK_IDS == (1, 2, 3, 4)
    assert models.ENGINE_DECK_IDS == (1, 2, 3, 4, 5, 6, 7, 8)
    assert opendj_wire.KNOWN_DECK_IDS == frozenset({"1", "2", "3", "4"})
    assert opendj_wire.ENGINE_DECK_IDS == frozenset(str(i) for i in range(1, 9))
