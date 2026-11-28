"""Synthetic Engine v2 blobs built from the published libdjinterop layouts.

Layout references: https://github.com/xsco/libdjinterop/tree/main/src/djinterop/engine/v2
({quick_cues,loops,beat_data}_blob.cpp). These fixtures are independent of the
production decoder and do not read or modify a vendor database.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import FrozenInstanceError

import pytest

from apps.adapters.engine.blobs import (
    EngineBeatMarker,
    EngineBlobError,
    EngineLoop,
    EngineQuickCue,
    decode_beat_data,
    decode_loops,
    decode_quick_cues,
    inflate_qcompress,
)


def _compressed(payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + zlib.compress(payload)


def _cue(position: float, name: bytes = b"", argb: bytes = b"\xff\x11\x22\x33") -> bytes:
    return bytes([len(name)]) + name + struct.pack(">d", position) + argb


def _quick_payload(slots: tuple[bytes, ...]) -> bytes:
    return struct.pack(">q", len(slots)) + b"".join(slots) + struct.pack(">dBd", 123.0, 1, 456.0)


def _loop(
    start: float,
    end: float,
    start_set: int = 1,
    end_set: int = 1,
    name: bytes = b"",
) -> bytes:
    return bytes([len(name)]) + name + struct.pack("<ddBB", start, end, start_set, end_set) + b"\x80\xa1\xb2\xc3"


def _loop_payload(slots: tuple[bytes, ...]) -> bytes:
    # Unlike the other two columns, Track.loops has no compression envelope.
    return struct.pack("<q", len(slots)) + b"".join(slots)


def _beat_payload(
    default: tuple[tuple[float, int, int], ...] = (),
    adjusted: tuple[tuple[float, int, int], ...] = (),
    rate: float = 48000.0,
    samples: float = 480000.0,
) -> bytes:
    payload = struct.pack(">ddB", rate, samples, 1)
    for grid in (default, adjusted):
        payload += struct.pack(">q", len(grid))
        for offset, beat, count in grid:
            payload += struct.pack("<dqii", offset, beat, count, 4)
    return payload


def test_quick_cues_preserve_three_pad_indexes_positions_names_and_rgb() -> None:
    slots = (
        _cue(0.0, "Entrée".encode(), b"\x00\xff\x00\x7f"),
        _cue(-1.0),
        _cue(-1.0),
        _cue(72000.0, b"Drop", b"\xff\x12\x34\x56"),
        _cue(-1.0),
        _cue(-1.0),
        _cue(-1.0),
        _cue(24.0, b"Tail", b"\x80\x00\xab\xcd"),
    )
    blob = _compressed(_quick_payload(slots))
    cues = decode_quick_cues(blob, 48000.0)
    assert cues == (
        EngineQuickCue(0, 0.0, 0xFF007F, "Entrée"),
        EngineQuickCue(3, 1500.0, 0x123456, "Drop"),
        EngineQuickCue(7, 0.5, 0x00ABCD, "Tail"),
    )
    assert decode_quick_cues(blob, 44100.0)[1].position_ms == pytest.approx(1632.65306122449)


def test_raw_loops_return_one_set_pad_with_start_and_length() -> None:
    slots = (
        (_loop(-1.0, -1.0, 0, 0),) * 5 + (_loop(24000.0, 120000.0, name=b"Chorus"),) + (_loop(-1.0, -1.0, 0, 0),) * 2
    )
    blob = _loop_payload(slots)
    assert decode_loops(blob, 48000.0) == (EngineLoop(5, 500.0, 2000.0, 0xA1B2C3, "Chorus"),)
    loop = decode_loops(blob, 44100.0)[0]
    assert loop.start_ms == pytest.approx(544.21768707483)
    assert loop.length_ms == pytest.approx(2176.87074829932)


@pytest.mark.parametrize(
    "start,end,start_set,end_set",
    [
        (0.0, 48000.0, 0, 0),
        (0.0, 48000.0, 1, 0),
        (0.0, 48000.0, 0, 1),
        (-1.0, 48000.0, 1, 1),
        (0.0, -1.0, 1, 1),
        (-1.0, -1.0, 0, 0),
    ],
)
def test_unset_and_half_set_loops_are_omitted(start, end, start_set, end_set) -> None:
    assert decode_loops(_loop_payload((_loop(start, end, start_set, end_set),)), 48000) == ()


@pytest.mark.parametrize("end", [0.0, 1.0])
def test_set_loop_requires_end_after_start(end: float) -> None:
    with pytest.raises(EngineBlobError, match="exceed"):
        decode_loops(_loop_payload((_loop(1.0, end),)), 48000)


def test_adjusted_grid_wins_and_bpm_uses_outgoing_count_not_beat_number_difference() -> None:
    blob = _compressed(
        _beat_payload(
            default=((0.0, 0, 4), (192000.0, 4, 0)),
            adjusted=((24000.0, 10, 4), (120000.0, 99, 0)),
        )
    )
    assert decode_beat_data(blob) == (
        EngineBeatMarker(500.0, 10, 4, 120.0),
        EngineBeatMarker(2500.0, 99, 0, None),
    )


def test_empty_adjusted_grid_uses_default_and_keeps_preroll_and_variable_tempo() -> None:
    blob = _compressed(
        _beat_payload(
            default=(
                (-24000.0, -1, 4),
                (72000.0, 3, 8),
                (200000.0, 11, 0),
            )
        )
    )
    markers = decode_beat_data(blob)
    assert markers[:2] == (
        EngineBeatMarker(-500.0, -1, 4, 120.0),
        EngineBeatMarker(1500.0, 3, 8, 180.0),
    )
    assert markers[2].position_ms == pytest.approx(4166.66666666667)
    assert markers[2].bpm is None


def test_empty_and_singleton_grids_do_not_invent_bpm() -> None:
    assert decode_beat_data(_compressed(_beat_payload())) == ()
    assert decode_beat_data(_compressed(_beat_payload(adjusted=((24000.0, 7, 0),)))) == (
        EngineBeatMarker(500.0, 7, 0, None),
    )


def test_empty_pad_lists_still_require_their_known_fields() -> None:
    assert decode_quick_cues(_compressed(_quick_payload(())), 48000) == ()
    assert decode_loops(_loop_payload(()), 48000) == ()


def test_inflate_accepts_complete_empty_and_nonempty_streams() -> None:
    assert inflate_qcompress(_compressed(b"")) == b""
    assert inflate_qcompress(_compressed(b"Engine")) == b"Engine"


@pytest.mark.parametrize(
    "blob",
    [
        b"",
        b"\x00",
        b"\x00\x00\x00",
        struct.pack(">I", 0),
        struct.pack(">I", 1) + b"invalid zlib",
        _compressed(b"abc")[:-1],
        _compressed(b"abc")[:-4],
        struct.pack(">I", 2) + zlib.compress(b"abc"),
        struct.pack(">I", 4) + zlib.compress(b"abc"),
        struct.pack(">I", 0) + zlib.compress(b"abc" * 10000),
        _compressed(b"abc") + b"junk",
        _compressed(b"abc") + zlib.compress(b"another stream"),
    ],
)
def test_unreadable_qcompress_is_rejected_by_helper_and_compressed_decoders(blob: bytes) -> None:
    with pytest.raises(EngineBlobError):
        inflate_qcompress(blob)
    with pytest.raises(EngineBlobError):
        decode_quick_cues(blob, 48000)
    with pytest.raises(EngineBlobError):
        decode_beat_data(blob)


def test_inflate_failure_keeps_its_cause() -> None:
    with pytest.raises(EngineBlobError) as error:
        inflate_qcompress(struct.pack(">I", 10) + b"invalid zlib")
    assert isinstance(error.value.__cause__, zlib.error)


def test_every_quick_cue_truncation_fails_including_trailer_after_valid_pads() -> None:
    payload = _quick_payload((_cue(0.0, b"One"), _cue(48000.0, b"Two")))
    for cutoff in range(len(payload)):
        with pytest.raises(EngineBlobError):
            decode_quick_cues(_compressed(payload[:cutoff]), 48000)


def test_every_loop_truncation_fails_even_after_a_valid_loop() -> None:
    payload = _loop_payload((_loop(0.0, 48000.0, name=b"One"), _loop(-1.0, -1.0, 0, 0)))
    for cutoff in range(len(payload)):
        with pytest.raises(EngineBlobError):
            decode_loops(payload[:cutoff], 48000)


def test_every_beat_data_truncation_fails_in_both_grids() -> None:
    payload = _beat_payload(default=((0.0, 0, 1),), adjusted=((48000.0, 1, 0),))
    for cutoff in range(len(payload)):
        with pytest.raises(EngineBlobError):
            decode_beat_data(_compressed(payload[:cutoff]))


@pytest.mark.parametrize("count", [-1, 9, 2**63 - 1])
def test_invalid_pad_counts_are_rejected(count: int) -> None:
    with pytest.raises(EngineBlobError):
        decode_quick_cues(_compressed(struct.pack(">q", count) + bytes(17)), 48000)
    with pytest.raises(EngineBlobError):
        decode_loops(struct.pack("<q", count), 48000)


@pytest.mark.parametrize("count", [-1, 2**63 - 1, 1])
@pytest.mark.parametrize("adjusted", [False, True])
def test_invalid_grid_counts_cannot_hide_in_either_grid(count: int, adjusted: bool) -> None:
    payload = struct.pack(">ddB", 48000.0, 480000.0, 1)
    payload += struct.pack(">qq", 0, count) if adjusted else struct.pack(">qq", count, 0)
    with pytest.raises(EngineBlobError):
        decode_beat_data(_compressed(payload))


@pytest.mark.parametrize("rate", [0.0, -1.0, float("nan"), float("inf"), -float("inf")])
def test_invalid_sample_rates_are_rejected(rate: float) -> None:
    with pytest.raises(EngineBlobError, match="sample rate"):
        decode_quick_cues(_compressed(_quick_payload((_cue(1.0),))), rate)
    with pytest.raises(EngineBlobError, match="sample rate"):
        decode_loops(_loop_payload((_loop(0.0, 48000.0),)), rate)
    with pytest.raises(EngineBlobError, match="sample rate"):
        decode_beat_data(_compressed(_beat_payload(rate=rate)))


@pytest.mark.parametrize("position", [-2.0, float("nan"), float("inf"), -float("inf")])
def test_invalid_pad_coordinates_fail_even_on_unset_slots(position: float) -> None:
    with pytest.raises(EngineBlobError):
        decode_quick_cues(_compressed(_quick_payload((_cue(position),))), 48000)
    for start, end in ((position, 48000.0), (0.0, position)):
        with pytest.raises(EngineBlobError):
            decode_loops(_loop_payload((_loop(start, end, 0, 0),)), 48000)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
def test_nonfinite_main_cues_and_unselected_grid_positions_fail(value: float) -> None:
    for trailer in (struct.pack(">dBd", value, 1, 0.0), struct.pack(">dBd", 0.0, 1, value)):
        with pytest.raises(EngineBlobError):
            decode_quick_cues(_compressed(struct.pack(">q", 0) + trailer), 48000)
    with pytest.raises(EngineBlobError):
        decode_beat_data(_compressed(_beat_payload(default=((value, 0, 0),), adjusted=((0.0, 0, 0),))))


@pytest.mark.parametrize("samples", [-1.0, float("nan"), float("inf")])
def test_invalid_track_sample_count_fails(samples: float) -> None:
    with pytest.raises(EngineBlobError, match="track sample count"):
        decode_beat_data(_compressed(_beat_payload(samples=samples)))


@pytest.mark.parametrize("next_offset,count", [(0.0, 1), (-1.0, 1), (48000.0, 0), (48000.0, -1)])
def test_invalid_beat_intervals_fail(next_offset: float, count: int) -> None:
    with pytest.raises(EngineBlobError):
        decode_beat_data(_compressed(_beat_payload(adjusted=((0.0, 0, count), (next_offset, 1, 0)))))


def test_arithmetic_overflow_is_a_blob_error() -> None:
    with pytest.raises(EngineBlobError):
        decode_quick_cues(_compressed(_quick_payload((_cue(1e308),))), 1.0)
    with pytest.raises(EngineBlobError):
        decode_loops(_loop_payload((_loop(0.0, 1e308),)), 1.0)
    for grid in (((-1e308, 0, 1), (1e308, 1, 0)), ((0.0, 0, 1), (5e-324, 1, 0)), ((1e308, 0, 0),)):
        with pytest.raises(EngineBlobError):
            decode_beat_data(_compressed(_beat_payload(adjusted=grid)))


@pytest.mark.parametrize("label", [b"\xff", b"\xc3"])
def test_invalid_utf8_labels_fail_in_both_pad_decoders(label: bytes) -> None:
    with pytest.raises(EngineBlobError) as error:
        decode_quick_cues(_compressed(_quick_payload((_cue(0.0, label),))), 48000)
    assert isinstance(error.value.__cause__, UnicodeDecodeError)
    with pytest.raises(EngineBlobError):
        decode_loops(_loop_payload((_loop(0.0, 48000.0, name=label),)), 48000)


def test_overstated_label_lengths_fail() -> None:
    with pytest.raises(EngineBlobError):
        decode_quick_cues(_compressed(struct.pack(">q", 1) + b"\xff" + bytes(29)), 48000)
    with pytest.raises(EngineBlobError):
        decode_loops(struct.pack("<q", 1) + b"\xff" + bytes(22), 48000)


def test_complete_known_payloads_tolerate_opaque_extensions() -> None:
    quick = _quick_payload((_cue(0.0),))
    loops = _loop_payload((_loop(0.0, 48000.0),))
    beats = _beat_payload(default=((0.0, 0, 0),))
    extension = b"\xffopaque\x00extension"
    assert decode_quick_cues(_compressed(quick + extension), 48000) == decode_quick_cues(_compressed(quick), 48000)
    assert decode_loops(loops + extension, 48000) == decode_loops(loops, 48000)
    assert decode_beat_data(_compressed(beats + extension)) == decode_beat_data(_compressed(beats))


def test_results_are_tuples_of_frozen_records() -> None:
    results = (
        decode_quick_cues(_compressed(_quick_payload((_cue(0.0),))), 48000),
        decode_loops(_loop_payload((_loop(0.0, 48000.0),)), 48000),
        decode_beat_data(_compressed(_beat_payload(default=((0.0, 0, 0),)))),
    )
    for result in results:
        assert isinstance(result, tuple)
        field = "start_ms" if isinstance(result[0], EngineLoop) else "position_ms"
        with pytest.raises(FrozenInstanceError):
            setattr(result[0], field, 10.0)
