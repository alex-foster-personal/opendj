from __future__ import annotations

from collections.abc import Mapping, Sequence

from capture_model import REALTIME_STATUS_FLOOR, Decoded


def is_realtime(status: int) -> bool:
    """System realtime bytes carry no channel and no data bytes."""
    return status >= REALTIME_STATUS_FLOOR


_KIND_BY_FAMILY: Mapping[int, str] = {
    0x80: "note_off",
    0x90: "note_on",
    0xA0: "aftertouch",
    0xB0: "cc",
    0xC0: "program",
    0xD0: "channel_pressure",
    0xE0: "pitchbend",
}


def message_kind(status: int) -> str:
    """Name the channel-voice family of ``status``, or ``other``."""
    return _KIND_BY_FAMILY.get(status & 0xF0, "other")


def decode_message(data: Sequence[int]) -> Decoded | None:
    """Decode a raw MIDI message, or return ``None`` when it carries no control.

    ``None`` means "deliberately not a control event": realtime/clock bytes, and
    anything shorter than status plus one data byte. Everything else decodes,
    including families the expected map does not use, so an unexpected family
    shows up as UNMAPPED rather than disappearing.
    """
    if not data:
        return None
    status = data[0]
    if is_realtime(status):
        return None
    if status < 0x80 or len(data) < 2:
        return None
    kind = message_kind(status)
    channel = (status & 0x0F) + 1
    code = data[1]
    value = data[2] if len(data) > 2 else 0
    return Decoded(status=status, kind=kind, channel=channel, code=code, value=value)


def is_note_release(decoded: Decoded) -> bool:
    """A release is either a note-off or the note-on-with-zero-velocity idiom."""
    return decoded.kind == "note_off" or (decoded.kind == "note_on" and decoded.value == 0)
