"""Edge sampler idle pre-render: slots with no cached clip are rendered to disk while no deck plays (issue 15145).

[if] the idle pass misses an uncached slot, re-renders a cached one, plays over a deck, or errors on missing audio [then] these fail, [else stop].

Regression one-liners:
  - if an idle pass leaves a slot with no cached clip unrendered then broken
  - if an idle pass renders a slot whose clip is already on disk then broken
  - if an idle pass runs ffmpeg while a deck plays then broken
  - if an idle pass raises on a track whose audio file is not on this machine then broken
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.webui.server import sampler_clips, sampler_prerender_idle
from apps.webui.server.sampler_catalogue import build_catalogue
from tests.webui.sampler_support import GRID, make_env

pytestmark = [pytest.mark.requires_ffmpeg]

REQ = "EDGESAMP-15180"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    renders: list[tuple[int, int]] = []
    real = sampler_clips.render_clip

    def counted(source: Path, in_ms: int, out_ms: int, dest: Path, *, low_priority: bool) -> None:
        assert low_priority, "the idle pass must render at low priority"
        renders.append((in_ms, out_ms))
        real(source, in_ms, out_ms, dest, low_priority=low_priority)

    monkeypatch.setattr(sampler_clips, "render_clip", counted)  # a spy: the real ffmpeg render still runs
    for base in make_env(tmp_path, monkeypatch):
        yield SimpleNamespace(**vars(base), renders=renders)


def _grid_slots(env: SimpleNamespace) -> list[dict[str, object]]:
    return [s for s in build_catalogue(env.request, env.app.state.backend).slots if s["stable_id"] == GRID]


@pytest.mark.requirement(REQ)
def test_if_a_slot_has_no_cached_clip_then_the_idle_pass_renders_it_and_skips_a_cached_one(
    env: SimpleNamespace,
) -> None:
    """[if] one slot has a clip on disk and another does not [then] the idle pass renders only the missing one, [else stop]."""
    first, *rest = _grid_slots(env)
    sampler_clips.rendered_clip(env.request, first, None, background=True)  # already cached before the pass
    env.renders.clear()
    rendered, yielded = sampler_prerender_idle.prerender_pass(env.app, limit=1)
    assert (rendered, yielded) == (1, False)
    assert env.renders and (first["in_ms"], first["out_ms"]) not in env.renders, env.renders
    assert sampler_clips.cached_clip(env.request, rest[0]["slot_id"], None) is not None  # type: ignore[arg-type]


@pytest.mark.requirement(REQ)
def test_if_a_deck_is_playing_then_the_idle_pass_renders_nothing(env: SimpleNamespace) -> None:
    """[if] a deck is playing [then] the idle pass yields and ffmpeg never runs, [else stop]."""
    env.app.state.ui_mirror = {"decks": {"1": {"playing": True}}}
    assert sampler_clips.deck_playing(env.request), "the fixture mirror must read as a playing deck"
    assert sampler_prerender_idle.prerender_pass(env.app) == (0, True)
    assert env.renders == []


@pytest.mark.requirement(REQ)
def test_if_the_audio_file_is_missing_then_the_idle_pass_skips_it_without_error(env: SimpleNamespace) -> None:
    """[if] a slot's audio file is not on this machine [then] the idle pass skips it without an error, [else stop]."""
    env.sources.audio.unlink()
    assert sampler_prerender_idle.prerender_pass(env.app) == (0, False)
    assert env.renders == []
