"""Mixxx release-note item extraction (COMPATINT-15891).

[if] a captured Mixxx notes page is extracted [then] each line becomes a feature, fix or uncertain item with the page's provenance, [else stop].
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from apps.compatint.extract import extract_items
from apps.compatint.items import NoteMeta

pytestmark = pytest.mark.requirement("COMPATINT-15891")

_FIXTURE = Path(__file__).parent / "fixtures" / "mixxx_release_notes_items.html"
_URL = "https://mixxx.org/release-notes/2.5.1/"
_CAPTURED_AT = "2026-11-17T03:00:00Z"


def _meta(page: str) -> NoteMeta:
    return NoteMeta(
        release="2.5.1",
        platform="macos",
        released_on="2025-04-25",
        primary_url=_URL,
        captured_at=_CAPTURED_AT,
        content_sha256=hashlib.sha256(page.encode("utf-8")).hexdigest(),
    )


def test_one_feature_and_one_fix_yield_two_items_with_provenance() -> None:
    """[if] a notes page lists one feature and one fixed bug [then] two items, feature and fix, carry URL, capture time and hash, [else stop]."""
    page = _FIXTURE.read_text(encoding="utf-8")
    two_line_page = page[: page.index("<h3>Controller Mappings</h3>")] + "</body></html>"
    meta = _meta(two_line_page)
    items = extract_items(two_line_page, meta)
    assert [(item.kind, item.text) for item in items] == [
        ("feature", "Add stem file support to the deck waveform overview"),
        ("fix", "Fix a crash when ejecting a track while the library is rescanning"),
    ]
    for item in items:
        assert (item.primary_url, item.captured_at, item.content_sha256) == (_URL, _CAPTURED_AT, meta.content_sha256)
        assert (item.release, item.platform, item.released_on) == ("2.5.1", "macos", "2025-04-25")
        assert item.uncertainty is None


def test_an_unclassifiable_line_is_kept_as_uncertain() -> None:
    """[if] a notes line cannot be classified [then] it is kept as an item with its uncertainty set, not dropped, [else stop]."""
    page = _FIXTURE.read_text(encoding="utf-8")
    items = extract_items(page, _meta(page))
    assert [item.kind for item in items] == ["feature", "fix", "uncertain"]
    ambiguous = items[2]
    assert ambiguous.text == "Numark Mixtrack Platinum FX: jog wheel sensitivity"
    assert ambiguous.uncertainty is not None and "Controller Mappings" in ambiguous.uncertainty
    assert ambiguous.primary_url == _URL
