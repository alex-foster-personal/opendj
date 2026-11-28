"""Issue #11472: playlist-detail PLAY IT pin pickers use semantic roles on WebKit.

Regression lines:
  - if getByLabel('Closer') returns then WebKit still flakes on the pin picker
  - if the not-computed copy disappears from the spec then the honest diff gate rots
  - if the spec stubs playlist routes then the webkit-deckload run stops being live
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SPEC = REPO_ROOT / "apps/webui/frontend/tests/e2e/playlist-detail.spec.ts"
NOT_COMPUTED = "Rekordbox/djay sync diff not computed for this playlist."


def _spec_text() -> str:
    return SPEC.read_text(encoding="utf-8")


@pytest.mark.requirement("AGT-12838")
def test_playlist_detail_spec_targets_closer_with_combobox_role() -> None:
    """[if] the spec uses getByLabel for Closer [then] WebKit cannot gate the picker, [else stop]."""
    text = _spec_text()
    assert "getByLabel('Closer'" not in text
    assert 'getByLabel("Closer"' not in text
    assert re.search(r"getByRole\(\s*'combobox'\s*,\s*\{\s*name:\s*'Closer'", text)


@pytest.mark.requirement("AGT-12838")
def test_playlist_detail_spec_keeps_play_it_pin_groups() -> None:
    """[if] Peak or opener groups leave the spec [then] PLAY IT pin UI is ungated, [else stop]."""
    text = _spec_text()
    assert "getByRole('group', { name: 'Peak pins' })" in text
    assert "getByRole('group', { name: 'Viable openers' })" in text
    assert "section.play-it" in text


@pytest.mark.requirement("AGT-12838")
def test_playlist_detail_spec_keeps_honest_not_computed_copy() -> None:
    """[if] the not-computed message is dropped from the spec [then] the diff gate rots, [else stop]."""
    text = _spec_text()
    assert NOT_COMPUTED in text
    assert "NOT_COMPUTED_MESSAGE" in text


@pytest.mark.requirement("AGT-12838")
def test_playlist_detail_spec_does_not_stub_playlist_routes() -> None:
    """[if] the spec stubs playlist success [then] webkit-deckload stops hitting the engine, [else stop]."""
    text = _spec_text()
    assert "route.fulfill" not in text
    assert "route(" not in text
    assert "page.route" not in text
