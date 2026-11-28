"""Phrase-boundary feed for the master deck (issue #11796).

[if] a phrase start fires twice without a seek back, fires off master, or fires with no phrases [then] looks land off the phrase, [else stop].
"""

from __future__ import annotations

from apps.lighting.phrase_feed import LightingPhraseEvent, PhraseFeed

STARTS = [0.0, 16000.0, 32000.0]


def test_the_master_deck_crossing_a_start_fires_once() -> None:
    """[if] the master playhead goes from 15000 to 17000 ms past the 16000 ms start [then] one event fires, then none at 20000 ms, [else stop]."""
    feed = PhraseFeed(STARTS, "ok")
    assert feed.status == "ok"
    assert feed.advance(1, 15000.0, is_master=True) == []
    assert feed.advance(1, 17000.0, is_master=True) == [LightingPhraseEvent(deck=1, start_ms=16000.0)]
    assert feed.advance(1, 20000.0, is_master=True) == []


def test_a_backward_seek_re_arms_the_start() -> None:
    """[if] the playhead is seeked back to 15000 and crosses 16000 again [then] a second event for 16000 fires, [else stop]."""
    feed = PhraseFeed(STARTS, "ok")
    feed.advance(1, 15000.0, is_master=True)
    assert len(feed.advance(1, 17000.0, is_master=True)) == 1
    assert feed.advance(1, 15000.0, is_master=True) == []
    assert feed.advance(1, 16500.0, is_master=True) == [LightingPhraseEvent(deck=1, start_ms=16000.0)]


def test_failed_phrases_or_a_non_master_deck_fire_nothing() -> None:
    """[if] own_phrases status is failed, or the crossing deck is not master [then] no events, and failed reads phrases_unavailable, [else stop]."""
    failed = PhraseFeed(STARTS, "failed")
    assert failed.status == "phrases_unavailable"
    failed.advance(1, 15000.0, is_master=True)
    assert failed.advance(1, 17000.0, is_master=True) == []

    feed = PhraseFeed(STARTS, "ok")
    feed.advance(2, 15000.0, is_master=False)
    assert feed.advance(2, 17000.0, is_master=False) == []
    assert feed.advance(2, 20000.0, is_master=True) == [], "a start crossed off master does not fire later"
    assert PhraseFeed([], None).status == "phrases_unavailable"
