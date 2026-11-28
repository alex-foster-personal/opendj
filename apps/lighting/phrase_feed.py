"""Phrase-boundary feed for the master deck (issue #11796; dj-fx-usage-patterns 5.3).

Lighting looks fire once when the playing deck crosses one of its analysed phrase starts. This
pure feed turns a playhead stream plus the `/anlz` phrase starts into boundary events: an event per
start a deck's playhead crosses going forward, only while that deck is master; a backward seek
re-arms the starts behind the playhead; and with no phrases (`own_phrases.status` `failed`, or no
starts at all) the feed says `phrases_unavailable` and emits nothing. Engine and Rust wiring later.

Requirements (mini-PRD):
  / One event per forward crossing of a start, on the master deck only.
    [if] a start already crossed fires again without a backward seek [then] broken
  / A failed phrase analysis is reported, never guessed.
    [if] status failed emits a boundary event [then] broken
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

FeedStatus = Literal["ok", "phrases_unavailable"]


@dataclass(frozen=True)
class LightingPhraseEvent:
    deck: int
    start_ms: float


class PhraseFeed:
    """Boundary events for one loaded track's phrase starts, per deck playhead."""

    def __init__(self, phrase_starts_ms: Sequence[float], own_phrases_status: str | None = None) -> None:
        self._starts = sorted(float(start) for start in phrase_starts_ms)
        self.status: FeedStatus = "phrases_unavailable" if own_phrases_status == "failed" or not self._starts else "ok"
        self._last_ms: dict[int, float] = {}

    def advance(self, deck: int, position_ms: float, is_master: bool) -> list[LightingPhraseEvent]:
        """The phrase starts `deck` crossed since its last position (none off master or unavailable)."""
        previous = self._last_ms.get(deck)
        self._last_ms[deck] = position_ms
        if previous is None or position_ms <= previous or not is_master or self.status != "ok":
            return []
        crossed = self._starts[bisect_right(self._starts, previous) : bisect_right(self._starts, position_ms)]
        return [LightingPhraseEvent(deck=deck, start_ms=start) for start in crossed]
