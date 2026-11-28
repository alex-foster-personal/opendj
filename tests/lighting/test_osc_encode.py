"""Lighting OSC datagrams decoded independently with the standard library.

[if] beat or phrase is encoded [then] its aligned OSC fields round-trip, [else stop].
[if] a deck is zero or a field cannot be encoded [then] OscError names the field, [else stop].
"""

from __future__ import annotations

import struct
from collections.abc import Callable

import pytest

from apps.lighting.osc import OscError, encode_beat, encode_phrase

pytestmark = pytest.mark.requirement("LIGHTING-16671")


def _read_string(packet: bytes, offset: int) -> tuple[str, int]:
    assert offset % 4 == 0
    end = packet.index(b"\0", offset)
    next_offset = (end + 4) // 4 * 4
    assert next_offset <= len(packet), "truncated padding"
    assert packet[end:next_offset] == bytes(next_offset - end), "non-zero padding"
    return packet[offset:end].decode("utf-8"), next_offset


def _decode(packet: bytes) -> tuple[str, str, tuple[int | float | str, ...]]:
    address, offset = _read_string(packet, 0)
    tags, offset = _read_string(packet, offset)
    assert address.startswith("/") and tags.startswith(",")
    args: list[int | float | str] = []
    for tag in tags[1:]:
        if tag == "s":
            value, offset = _read_string(packet, offset)
            args.append(value)
        elif tag in ("i", "f"):
            args.append(struct.unpack_from(">" + tag, packet, offset)[0])
            offset += 4
        else:
            raise AssertionError(f"unsupported typetag: {tag}")
    assert offset == len(packet), "unconsumed bytes"
    return address, tags, tuple(args)


def test_beat_wire_bytes_and_round_trip() -> None:
    packet = encode_beat(deck=1, beat=16.0, bpm=124.0)
    # Synthesized expected bytes, assembled independently of the encoder.
    expected = b"/opendj/lighting/beat\0\0\0" + b",iff\0\0\0\0" + struct.pack(">iff", 1, 16.0, 124.0)
    assert isinstance(packet, bytes)
    assert packet == expected
    assert _decode(packet) == ("/opendj/lighting/beat", ",iff", (1, 16.0, 124.0))
    assert packet[:24] == b"/opendj/lighting/beat\0\0\0"
    assert packet[24:32] == b",iff\0\0\0\0"


def test_phrase_wire_bytes_and_round_trip() -> None:
    packet = encode_phrase(deck=2, label="Chorus", mood="HIGH")
    expected = b"/opendj/lighting/phrase\0" + b",iss\0\0\0\0" + struct.pack(">i", 2) + b"Chorus\0\0" + b"HIGH\0\0\0\0"
    assert isinstance(packet, bytes)
    assert packet == expected
    assert _decode(packet) == ("/opendj/lighting/phrase", ",iss", (2, "Chorus", "HIGH"))
    assert packet[:24] == b"/opendj/lighting/phrase\0"
    assert packet[24:32] == b",iss\0\0\0\0"


@pytest.mark.parametrize("text", ["", "a", "ab", "abc", "abcd", "Café", "光", "🎵"])
def test_phrase_string_padding_uses_utf8_byte_length(text: str) -> None:
    packet = encode_phrase(deck=2, label=text, mood=text)
    assert _decode(packet) == ("/opendj/lighting/phrase", ",iss", (2, text, text))
    field_length = (len(text.encode("utf-8")) // 4 + 1) * 4
    assert len(packet) == 36 + 2 * field_length


@pytest.mark.parametrize("encode", [encode_beat, encode_phrase])
@pytest.mark.parametrize("deck", [0, -1, True, False, 1.0, "1", None, 2**31])
def test_invalid_decks_raise_osc_error(encode: Callable[..., bytes], deck: object) -> None:
    with pytest.raises(OscError, match="deck"):
        if encode is encode_beat:
            encode(deck=deck, beat=16.0, bpm=124.0)
        elif encode is encode_phrase:
            encode(deck=deck, label="Chorus", mood="HIGH")


@pytest.mark.parametrize("deck", [5, 2**31 - 1])
def test_positive_int32_decks_are_not_limited_to_four(deck: int) -> None:
    assert _decode(encode_beat(deck, 1.0, 120.0))[2][0] == deck
    assert _decode(encode_phrase(deck, "Verse", "low"))[2][0] == deck


def test_integer_beat_and_bpm_still_encode_as_float32() -> None:
    _, tags, args = _decode(encode_beat(1, 16, 124))
    assert tags == ",iff" and args == (1, 16.0, 124.0)
    assert isinstance(args[1], float) and isinstance(args[2], float)


@pytest.mark.parametrize("field", ["beat", "bpm"])
@pytest.mark.parametrize("value", [True, "124", None, float("nan"), float("inf"), -float("inf"), 1e40, 10**400])
def test_invalid_float_fields_raise_osc_error(field: str, value: object) -> None:
    values = {"beat": 16.0, "bpm": 124.0, field: value}
    with pytest.raises(OscError, match=field):
        encode_beat(deck=1, **values)  # type: ignore[arg-type]


def test_finite_float32_values_have_no_musical_bounds() -> None:
    assert _decode(encode_beat(1, -0.5, 0.0))[2] == (1, -0.5, 0.0)
    max_float = struct.unpack(">f", b"\x7f\x7f\xff\xff")[0]
    assert _decode(encode_beat(1, max_float, -max_float))[2] == (1, max_float, -max_float)


@pytest.mark.parametrize("field", ["label", "mood"])
@pytest.mark.parametrize("value", ["bad\0suffix", 12, None, "\ud800"])
def test_invalid_strings_raise_osc_error(field: str, value: object) -> None:
    values = {"label": "Chorus", "mood": "HIGH", field: value}
    with pytest.raises(OscError, match=field):
        encode_phrase(deck=2, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize("offset", [29, 31, 43, 49, 51])
def test_independent_decoder_detects_damaged_padding(offset: int) -> None:
    packet = bytearray(encode_phrase(2, "Chorus", "HIGH"))
    packet[offset] = 1
    with pytest.raises(AssertionError, match="non-zero padding"):
        _decode(bytes(packet))


def test_independent_decoder_detects_damaged_address_padding() -> None:
    packet = bytearray(encode_beat(1, 16.0, 124.0))
    packet[22] = 1
    with pytest.raises(AssertionError, match="non-zero padding"):
        _decode(bytes(packet))


def test_independent_decoder_detects_truncated_padding() -> None:
    with pytest.raises(AssertionError, match="truncated padding"):
        _decode(encode_phrase(2, "Chorus", "HIGH")[:-1])
