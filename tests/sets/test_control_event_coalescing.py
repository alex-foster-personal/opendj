"""SETREC-16412: per-control 10 ms continuous coalescing (issue #12601)."""

from __future__ import annotations

import pytest

from apps.sets.control_events import RawControlStamp, coalesce_continuous

_SR = 48_000
_QUANTUM = int(_SR * 0.01)


def _set_stamp(control: str, sample: int, value: float) -> RawControlStamp:
    return RawControlStamp(
        sample=sample,
        sample_rate=_SR,
        control=control,
        value=value,
        kind="set",
        source="user",
        deck=1,
    )


def _trigger_stamp(control: str, sample: int) -> RawControlStamp:
    return RawControlStamp(
        sample=sample,
        sample_rate=_SR,
        control=control,
        value=True,
        kind="trigger",
        source="user",
        deck=1,
    )


@pytest.mark.requirement("SETREC-16412")
def test_same_continuous_control_keeps_first_and_last_in_one_quantum() -> None:
    """[if] one control bursts in 10ms [then] first and last values only, [else stop]."""
    stamps = [
        _set_stamp("deck.1.tempo", 0, 1.0),
        _set_stamp("deck.1.tempo", _QUANTUM // 2, 1.05),
        _set_stamp("deck.1.tempo", _QUANTUM - 1, 1.1),
    ]
    merged = coalesce_continuous(stamps, sample_rate=_SR)
    assert len(merged) == 2
    assert merged[0].value == 1.0
    assert merged[0].sample == 0
    assert merged[1].value == 1.1
    assert merged[1].sample == _QUANTUM - 1


@pytest.mark.requirement("SETREC-16412")
def test_interleaved_continuous_controls_coalesce_independently() -> None:
    """[if] controls interleave in one quantum [then] each coalesces alone, [else stop]."""
    stamps = [
        _set_stamp("deck.1.tempo", 0, 1.0),
        _set_stamp("deck.1.tempo_fader", 10, 0.5),
        _set_stamp("deck.1.tempo", _QUANTUM // 2, 1.05),
        _set_stamp("deck.1.tempo", _QUANTUM - 1, 1.1),
    ]
    merged = coalesce_continuous(stamps, sample_rate=_SR)
    assert len(merged) == 3
    assert [s.control for s in merged] == [
        "deck.1.tempo",
        "deck.1.tempo_fader",
        "deck.1.tempo",
    ]
    assert merged[0].value == 1.0
    assert merged[1].value == 0.5
    assert merged[2].value == 1.1


@pytest.mark.requirement("SETREC-16412")
def test_triggers_in_one_quantum_all_preserved() -> None:
    """[if] triggers share one quantum [then] every trigger remains, [else stop]."""
    stamps = [
        _trigger_stamp("deck.1.cue", 0),
        _trigger_stamp("deck.1.cue", 5),
        _trigger_stamp("deck.1.cue", _QUANTUM - 1),
    ]
    merged = coalesce_continuous(stamps, sample_rate=_SR)
    assert len(merged) == 3
    assert [s.sample for s in merged] == [0, 5, _QUANTUM - 1]


@pytest.mark.requirement("SETREC-16412")
def test_continuous_coalescing_resets_across_quanta() -> None:
    """[if] same control spans two quanta [then] endpoints per window, [else stop]."""
    stamps = [
        _set_stamp("deck.1.tempo", 0, 1.0),
        _set_stamp("deck.1.tempo", _QUANTUM // 2, 1.05),
        _set_stamp("deck.1.tempo", _QUANTUM, 1.1),
        _set_stamp("deck.1.tempo", _QUANTUM + _QUANTUM // 2, 1.15),
    ]
    merged = coalesce_continuous(stamps, sample_rate=_SR)
    assert len(merged) == 4
    assert [s.sample for s in merged] == [0, _QUANTUM // 2, _QUANTUM, _QUANTUM + _QUANTUM // 2]
