"""Pure OSC 1.0 beat (,iff) and phrase (,iss) datagrams for a caller to send.

Strings are UTF-8, NUL-terminated and padded to four bytes. Numeric arguments
are big-endian int32 or finite float32; deck numbers are positive int32 values.
"""

from __future__ import annotations

import math
import struct

BEAT_ADDRESS = "/opendj/lighting/beat"
PHRASE_ADDRESS = "/opendj/lighting/phrase"
BEAT_TAGS = ",iff"
PHRASE_TAGS = ",iss"
INT32_MAX = 2**31 - 1


class OscError(ValueError):
    """A lighting message field cannot be represented by its OSC wire type."""


def _encode_string(value: str, field: str) -> bytes:
    if not isinstance(value, str) or "\0" in value:
        raise OscError(f"{field} must be a string without NUL")
    try:
        terminated = value.encode("utf-8") + b"\0"
    except UnicodeEncodeError as error:
        raise OscError(f"{field} must be valid UTF-8") from error
    return terminated + bytes(-len(terminated) % 4)


def _validate_deck(deck: int) -> None:
    if isinstance(deck, bool) or not isinstance(deck, int) or not 1 <= deck <= INT32_MAX:
        raise OscError("deck must be a positive int32")


def _encode_float(value: float, field: str) -> bytes:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OscError(f"{field} must be a finite float32")
    try:
        number = float(value)
        if not math.isfinite(number):
            raise OscError(f"{field} must be a finite float32")
        return struct.pack(">f", number)
    except (OverflowError, struct.error) as error:
        raise OscError(f"{field} is outside the float32 range") from error


def encode_beat(deck: int, beat: float, bpm: float) -> bytes:
    """Encode /opendj/lighting/beat with deck:int, beat:float and bpm:float."""
    _validate_deck(deck)
    return (
        _encode_string(BEAT_ADDRESS, "address")
        + _encode_string(BEAT_TAGS, "typetags")
        + struct.pack(">i", deck)
        + _encode_float(beat, "beat")
        + _encode_float(bpm, "bpm")
    )


def encode_phrase(deck: int, label: str, mood: str) -> bytes:
    """Encode /opendj/lighting/phrase with deck:int, label:string and mood:string."""
    _validate_deck(deck)
    return (
        _encode_string(PHRASE_ADDRESS, "address")
        + _encode_string(PHRASE_TAGS, "typetags")
        + struct.pack(">i", deck)
        + _encode_string(label, "label")
        + _encode_string(mood, "mood")
    )
