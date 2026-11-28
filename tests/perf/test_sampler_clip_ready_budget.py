"""Sampler click to ready, server half: a cold clip render and a warm repeat stay inside their budgets (#15145).

The performance register's "Sampler click to ready" row names two targets for press to ready: p95 under
400 ms for a clip the server has never rendered and under 50 ms once it holds the clip. This test holds the
server's share of both on the sampler test fixture, through the real route and the real ffmpeg render:
the median of three cold renders of a 4-beat loop, and the median of three warm repeats. On silver the
cold render is about 55 ms and the warm repeat about 1 ms, so the budgets leave room for a slow CI runner
and still catch a render that decodes the whole file, re-encodes artwork, or a cache that stops hitting.

Regression one-liners:
  - [if] the median cold render of a short loop clip exceeds 400 ms on the fixture [then] broken, [else stop].
  - [if] the median warm repeat of a served clip exceeds 50 ms on the fixture [then] broken, [else stop].
"""

from __future__ import annotations

import statistics
import time
from types import SimpleNamespace

import pytest

from tests.webui.test_sampler_clips import _capture, _clip, env  # noqa: F401  # env is the route fixture

pytestmark = [pytest.mark.requires_ffmpeg, pytest.mark.requirement("PERF-15168")]

COLD_BUDGET_MS = 400.0
WARM_BUDGET_MS = 50.0
#: Three 4-beat loops (120 BPM fixture) at different places in the track, so each render is cold.
LOOPS_MS = ((1_000, 3_000), (61_000, 63_000), (121_000, 123_000))


def _timed_ms(client, slot_id: str) -> float:
    start = time.perf_counter()
    response = _clip(client, slot_id)
    elapsed = (time.perf_counter() - start) * 1000.0
    assert response.status_code == 200, response.text
    return elapsed


def test_if_a_short_loop_clip_renders_cold_or_repeats_warm_then_each_is_inside_its_budget(env: SimpleNamespace) -> None:  # noqa: F811
    """[if] the median cold render exceeds 400 ms or the median warm repeat 50 ms [then] broken, [else stop]."""
    slots = [_capture(env.client, in_ms, out_ms) for in_ms, out_ms in LOOPS_MS]
    cold = [_timed_ms(env.client, slot) for slot in slots]
    warm = [_timed_ms(env.client, slot) for slot in slots]
    assert len(env.renders) == len(slots), "each loop rendered exactly once: the warm repeats came from the cache"
    assert statistics.median(cold) <= COLD_BUDGET_MS, f"cold renders {cold} ms over the {COLD_BUDGET_MS} ms budget"
    assert statistics.median(warm) <= WARM_BUDGET_MS, f"warm repeats {warm} ms over the {WARM_BUDGET_MS} ms budget"
