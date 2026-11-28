"""Mixer channel meter follows the channel fader (issue #11321, pin 3dc62dbb909c).

Since #14938 the channel bar draws heardDb, measured on the graph's heardSource, which sits
after the channel fader (pinned headlessly in
apps/webui/frontend/tests/unit/channel-meter-heard-after-fader.test.mjs, #15763).
[if] heardSource moves upstream of the fader or the bar stops drawing heardDb [then] the fader stops moving it, [else stop].
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CHANNEL_LEVEL_METER = REPO_ROOT / "apps/webui/frontend/src/lib/components/rb/mixer/ChannelLevelMeter.svelte"
DECK_CHANNEL_GRAPH = REPO_ROOT / "apps/webui/frontend/src/lib/rb/deck-channel-graph.ts"
GRAPH_CORE = REPO_ROOT / "apps/webui/frontend/src/lib/rb/deck-channel-graph-core.ts"
# The fader cases moved to the production sibling when meter-artifact.spec.ts was split (8db88cb217).
METER_ARTIFACT = REPO_ROOT / "apps/webui/frontend/tests/e2e/meter-artifact-production.spec.ts"
CHANNEL_HARNESS = REPO_ROOT / "apps/webui/frontend/tests/e2e/fixtures/channel-meter-browser-entry.ts"

pytestmark = pytest.mark.requirement("METERCAL-05")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_channel_meter_bar_draws_heard_db() -> None:
    """[if] the bar reads anything but heardDb [then] it stops showing the level the fader produces (#14938), [else stop]."""
    src = _read(CHANNEL_LEVEL_METER)
    assert "const channelDb = reading.heardDb" in src
    assert "segmentsLitFromDbfs(channelDb, thresholds)" in src
    assert "db = channelDb" in src


def _taps_the_fader(src: str) -> bool:
    """The meter tap reads the fader node, however the formatter wraps the push (#15092 split it over lines)."""
    return re.search(r"meterSources\.push\(\{\s*tap,\s*source: fader\b", src) is not None


def test_deck_graph_taps_the_channel_fader_node() -> None:
    """[if] the tap is not on fader [then] the slider and meter disagree, [else stop]."""
    graph = _read(GRAPH_CORE)
    assert _taps_the_fader(graph)
    assert "source: high" not in graph


def test_meter_artifact_covers_closed_fader_then_unity() -> None:
    """[if] unity restore is untested [then] post-fader rise after close is unproven, [else stop]."""
    spec = _read(METER_ARTIFACT)
    assert "readChannelMeterAtFaderGains([1, 0, 1])" in spec
    assert "unity fader must rise again on the post-fader tap" in spec


def test_browser_harness_drives_production_fader_gain() -> None:
    """[if] the harness skips fader.gain [then] graph proof is fake, [else stop]."""
    harness = _read(CHANNEL_HARNESS)
    assert "buildDeckChannelGraphCore" in harness
    assert "deckNodes.fader.gain.setValueAtTime(value, ctx.currentTime)" in harness
    assert "readChannelMeterAtFaderGains" in harness
    assert _taps_the_fader(_read(GRAPH_CORE))


def test_harness_and_production_share_one_channel_graph_builder() -> None:
    """[if] production or the harness builds its own channel graph [then] the harness stops covering production wiring (#12665), [else stop]."""
    production = _read(DECK_CHANNEL_GRAPH)
    assert "return buildDeckChannelGraphCore({" in production
    assert "createGain(" not in production
    assert "meterSources.push(" not in production
    harness = _read(CHANNEL_HARNESS)
    assert "from '$lib/rb/deck-channel-graph-core'" in harness
    assert "createBiquadFilter(" not in harness
    assert not _taps_the_fader(harness)
    assert not (REPO_ROOT / "apps/webui/frontend/src/lib/rb/deck-channel-meter-harness-graph.ts").exists()


def test_next_observation_floors_when_fader_closes() -> None:
    """[if] close fader omits silent observation wait [then] floor timing is wrong, [else stop]."""
    harness = _read(CHANNEL_HARNESS)
    assert "waitForSilentObservationAfter" in harness
    spec = _read(METER_ARTIFACT)
    assert "floors on the next observation when the channel fader closes" in spec
