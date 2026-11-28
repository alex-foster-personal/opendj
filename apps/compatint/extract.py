"""Extract classified items from a captured Mixxx release-notes page.

The page is the rendered changelog shape: section headings (``Features``,
``Fixes``, ``Controller Mappings`` ...) over bullet lists. A line is a feature
or a fix when its section heading or its own leading verb says so and the two
do not disagree; anything else is kept as ``uncertain`` with the reason, never
dropped. Keyword rules only: no classifier model.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

from apps.compatint.items import ItemKind, NoteMeta, ReleaseNoteItem

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_FEATURE_HEADING = re.compile(r"\b(?:features?|new|added|additions?|improvements?)\b", re.IGNORECASE)
_FIX_HEADING = re.compile(r"\b(?:fix(?:es|ed)?|bug ?fix(?:es)?|bugs?)\b", re.IGNORECASE)
_FEATURE_LINE = re.compile(r"^(?:add(?:s|ed)?|new|introduce[sd]?|support(?:s|ed)?|allow(?:s|ed)?)\b", re.IGNORECASE)
_FIX_LINE = re.compile(r"^(?:fix(?:es|ed)?|resolve[sd]?|prevent(?:s|ed)?|avoid(?:s|ed)?)\b", re.IGNORECASE)


class _NotesParser(HTMLParser):
    """Collect ``(section heading, list item text)`` pairs in page order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[tuple[str, str]] = []
        self._heading = ""
        self._heading_parts: list[str] | None = None
        self._item_parts: list[str] | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HEADINGS:
            self._heading_parts = []
        elif tag == "li":
            self._depth += 1
            if self._depth == 1:
                self._item_parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _HEADINGS and self._heading_parts is not None:
            self._heading = " ".join("".join(self._heading_parts).split())
            self._heading_parts = None
        elif tag == "li" and self._depth:
            self._depth -= 1
            if self._depth == 0 and self._item_parts is not None:
                text = " ".join("".join(self._item_parts).split())
                if text:
                    self.lines.append((self._heading, text))
                self._item_parts = None

    def handle_data(self, data: str) -> None:
        if self._heading_parts is not None:
            self._heading_parts.append(data)
        elif self._item_parts is not None:
            self._item_parts.append(data)


def _side(text: str, feature: re.Pattern[str], fix: re.Pattern[str]) -> ItemKind | None:
    is_feature, is_fix = bool(feature.search(text)), bool(fix.search(text))
    if is_feature == is_fix:
        return None
    return "feature" if is_feature else "fix"


def classify(heading: str, text: str) -> tuple[ItemKind, str | None]:
    """``(kind, uncertainty)`` for one line under ``heading``."""
    by_heading = _side(heading, _FEATURE_HEADING, _FIX_HEADING)
    by_line = _side(text, _FEATURE_LINE, _FIX_LINE)
    if by_heading and by_line and by_heading != by_line:
        return "uncertain", f"section {heading!r} says {by_heading} but the line reads as a {by_line}"
    kind = by_heading or by_line
    if kind is None:
        return "uncertain", f"neither section {heading!r} nor the line's wording says feature or fix"
    return kind, None


def extract_items(note_html: str, meta: NoteMeta) -> list[ReleaseNoteItem]:
    """Every list line of the notes page as an item carrying the page's provenance, in page order."""
    parser = _NotesParser()
    parser.feed(note_html)
    parser.close()
    items = []
    for heading, text in parser.lines:
        kind, uncertainty = classify(heading, text)
        items.append(
            ReleaseNoteItem(
                kind=kind,
                text=text,
                release=meta.release,
                platform=meta.platform,
                released_on=meta.released_on,
                primary_url=meta.primary_url,
                captured_at=meta.captured_at,
                content_sha256=meta.content_sha256,
                uncertainty=uncertainty,
            )
        )
    return items
