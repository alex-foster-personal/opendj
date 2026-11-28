"""Acceptance tests for the single DMX universe buffer.

[if] a universe is mutated or copied [then] 512 bounded slots stay independent, [else stop].
"""

import pytest

from apps.lighting.universe import Universe

pytestmark = pytest.mark.requirement("LIGHTING-16674")


def test_default_universe_starts_with_512_zero_slots() -> None:
    """[if] Universe() is constructed [then] every slot reads zero, [else stop]."""
    universe = Universe()
    assert universe.number == 0
    assert [universe.get(slot) for slot in range(1, 513)] == [0] * 512
    assert universe.to_bytes() == bytes(512)


def test_boundary_slots_map_to_first_and_last_bytes() -> None:
    """[if] boundary slots are set [then] their bytes use zero-based indexes, [else stop]."""
    universe = Universe()
    universe.set(1, 255)
    frame = universe.to_bytes()
    assert isinstance(frame, bytes)
    assert len(frame) == 512
    assert frame[0] == universe.get(1) == 255
    assert frame[1:] == bytes(511)
    universe.set(512, 123)
    assert universe.to_bytes()[511] == universe.get(512) == 123


@pytest.mark.parametrize("slot", [0, 513])
def test_invalid_slots_fail_without_changing_the_buffer(slot: int) -> None:
    """[if] a slot is outside 1..512 [then] reads and writes raise ValueError, [else stop]."""
    universe = Universe()
    universe.set(1, 42)
    before = universe.to_bytes()
    with pytest.raises(ValueError, match=r"1\.\.512"):
        universe.set(slot, 1)
    with pytest.raises(ValueError, match=r"1\.\.512"):
        universe.get(slot)
    assert universe.to_bytes() == before


@pytest.mark.parametrize("value", [-1, 256])
def test_invalid_values_fail_before_writing(value: int) -> None:
    """[if] a value is outside 0..255 [then] set fails without mutation, [else stop]."""
    universe = Universe()
    universe.set(2, 42)
    before = universe.to_bytes()
    with pytest.raises(ValueError, match=r"0\.\.255"):
        universe.set(2, value)
    assert universe.to_bytes() == before


@pytest.mark.parametrize("value", [0, 17, 255])
def test_fill_replaces_every_slot(value: int) -> None:
    """[if] fill receives a legal value [then] all 512 slots equal it, [else stop]."""
    universe = Universe()
    universe.set(1, 42)
    universe.fill(value)
    assert [universe.get(slot) for slot in range(1, 513)] == [value] * 512
    assert universe.to_bytes() == bytes([value]) * 512


@pytest.mark.parametrize("value", [-1, 256])
def test_invalid_fill_preserves_the_buffer(value: int) -> None:
    """[if] fill receives an illegal value [then] all slots stay unchanged, [else stop]."""
    universe = Universe()
    universe.set(512, 42)
    before = universe.to_bytes()
    with pytest.raises(ValueError, match=r"0\.\.255"):
        universe.fill(value)
    assert universe.to_bytes() == before
    assert len(universe.to_bytes()) == 512


def test_byte_snapshots_survive_set_fill_and_load() -> None:
    """[if] slots change after export [then] prior bytes remain unchanged, [else stop]."""
    universe = Universe()
    before = universe.to_bytes()
    universe.set(1, 255)
    assert before == bytes(512)
    after_set = universe.to_bytes()
    universe.fill(17)
    assert after_set == bytes([255]) + bytes(511)
    after_fill = universe.to_bytes()
    universe.load(bytes([23]) * 512)
    assert after_fill == bytes([17]) * 512
    assert universe.frame() == universe.to_bytes() == bytes([23]) * 512


@pytest.mark.parametrize("length", [0, 511, 513])
def test_load_rejects_wrong_frame_lengths(length: int) -> None:
    """[if] load receives a frame of the wrong size [then] no slot changes, [else stop]."""
    universe = Universe()
    universe.fill(17)
    before = universe.to_bytes()
    with pytest.raises(ValueError, match="512 slots"):
        universe.load(bytes(length))
    assert universe.to_bytes() == before


@pytest.mark.parametrize("change_copy", [False, True])
@pytest.mark.parametrize("operation", ["set", "fill", "load"])
def test_copy_preserves_number_and_owns_independent_slots(change_copy: bool, operation: str) -> None:
    """[if] either copy changes [then] the other keeps its number and bytes, [else stop]."""
    original = Universe(7)
    original.load(bytes(range(256)) * 2)
    copied = original.copy()
    before = original.to_bytes()
    assert copied is not original
    assert copied.number == original.number == 7
    assert copied.to_bytes() == before
    changed, unchanged = (copied, original) if change_copy else (original, copied)
    if operation == "set":
        changed.set(1, 42)
    elif operation == "fill":
        changed.fill(42)
    elif operation == "load":
        changed.load(bytes([42]) * 512)
    assert changed.to_bytes() != before
    assert unchanged.to_bytes() == before


def test_separate_universes_own_independent_slots() -> None:
    """[if] one new universe changes [then] another stays zero-filled, [else stop]."""
    first, second = Universe(), Universe()
    first.fill(17)
    assert second.to_bytes() == bytes(512)


@pytest.mark.parametrize("number", [-1, 64000])
def test_explicit_universe_number_bounds_remain_enforced(number: int) -> None:
    """[if] a universe number is outside 0..63999 [then] construction fails, [else stop]."""
    with pytest.raises(ValueError, match=r"0\.\.63999"):
        Universe(number)
