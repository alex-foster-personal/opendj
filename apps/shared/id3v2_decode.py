"""ID3v2 frame decoders and string helpers, split out of :mod:`apps.shared.id3v2`.

:mod:`apps.shared.id3v2` stays the public entry point and re-exports these names.
"""

from __future__ import annotations

import functools

from apps.shared.id3v2 import _ENC_LATIN1, _ENC_UTF8, _ENC_UTF16, _ENC_UTF16BE, Id3Error


# ============================================================ decoders ======
def _check_text_encoding(encoding: int, major: int) -> None:
    """Reject a text encoding byte that the frame's version does not define. v2.3 has only 0 and 1; v2.4 adds 2 and 3.

    ``major`` is 0 for a frame built in memory, which is not checked against a version.
    """
    if major == 3 and encoding > _ENC_UTF16:
        raise Id3Error(f"ID3v2.3 frame uses text encoding byte {encoding}, which only v2.4 defines")
    if major == 4 and encoding > _ENC_UTF8:
        raise Id3Error(f"ID3v2.4 frame uses text encoding byte {encoding}, which the spec does not define")


def _decode_text_values(data: bytes, major: int = 0, errors: str = "replace") -> list[str]:
    if not data:
        return []
    encoding, raw = data[0], data[1:]
    _check_text_encoding(encoding, major)
    return [v for v in _decode_string(raw, encoding, errors).split("\x00") if v != ""] if raw else []


def _malformed_as_id3_error(decode):
    """A decoder that indexes past a short or NUL-less body raises Id3Error, not IndexError.

    A frame a tag writer damaged is an unreadable tag, which callers count as a
    loss; an IndexError would escape them and stop the whole read.
    """

    @functools.wraps(decode)
    def checked(data: bytes, major: int = 0, errors: str = "replace"):
        try:
            return decode(data, major, errors)
        except (IndexError, ValueError) as exc:
            raise Id3Error(f"malformed {decode.__name__.removeprefix('_decode_')} frame body") from exc

    return checked


@_malformed_as_id3_error
def _decode_txxx(data: bytes, major: int = 0, errors: str = "replace") -> tuple[str, list[str]]:
    encoding = data[0]
    _check_text_encoding(encoding, major)
    order = _ByteOrder()
    desc_raw, rest = _split_description(data[1:], encoding, errors)
    description = _decode_string(desc_raw, encoding, errors, order)
    values = [v for v in _decode_string(rest, encoding, errors, order).split("\x00") if v != ""]
    return description, values


@_malformed_as_id3_error
def _decode_comm(data: bytes, major: int = 0, errors: str = "replace") -> tuple[str, str, str]:
    encoding = data[0]
    _check_text_encoding(encoding, major)
    language_raw = data[1:4]
    if errors == "strict" and not (len(language_raw) == 3 and language_raw.isascii() and language_raw.isalpha()):
        # The language is an ISO-639-2 code: three ASCII letters, with "XXX" for unknown. Anything else is damage.
        raise UnicodeDecodeError("ascii", language_raw, 0, len(language_raw), "COMM language is not an ISO-639-2 code")
    language = language_raw.decode("latin-1", errors="replace")
    order = _ByteOrder()
    desc_raw, text_raw = _split_description(data[4:], encoding, errors)
    description = _decode_string(desc_raw, encoding, errors, order)
    return language, description, _decode_string(text_raw, encoding, errors, order).rstrip("\x00")


@_malformed_as_id3_error
def _decode_geob(data: bytes, major: int = 0, errors: str = "replace") -> tuple[str, str, str, bytes]:
    encoding = data[0]
    _check_text_encoding(encoding, major)
    mime_raw, rest = data[1:].split(b"\x00", 1)
    filename_raw, rest = _split_required_terminator(rest, encoding)
    desc_raw, payload = _split_required_terminator(rest, encoding)
    order = _ByteOrder()
    return (
        mime_raw.decode("latin-1"),
        _decode_string(filename_raw, encoding, errors, order),
        _decode_string(desc_raw, encoding, errors, order),
        payload,
    )


@_malformed_as_id3_error
def _decode_apic(data: bytes, major: int = 0, errors: str = "replace") -> tuple[str, int, str, bytes]:
    encoding = data[0]
    _check_text_encoding(encoding, major)
    mime_raw, rest = data[1:].split(b"\x00", 1)
    picture_type = rest[0]
    desc_raw, image = _split_description(rest[1:], encoding, errors)
    return mime_raw.decode("latin-1"), picture_type, _decode_string(desc_raw, encoding, errors), image


# ============================================================ strings =======
class _ByteOrder:
    """The UTF-16 byte order a frame's strings share. The first byte-order mark in the frame sets it."""

    def __init__(self) -> None:
        self.codec: str | None = None


def _decode_string(raw: bytes, encoding: int, errors: str = "replace", order: _ByteOrder | None = None) -> str:
    if encoding == _ENC_LATIN1:
        return raw.decode("latin-1")
    if encoding == _ENC_UTF16:
        return _decode_utf16_with_bom(raw, errors, order or _ByteOrder())
    if encoding == _ENC_UTF16BE:
        # Encoding 2 is UTF-16BE without a byte-order mark, in every NUL-separated value, so a strict read rejects one.
        values = _split_utf16(raw)
        if errors == "strict" and any(v[:2] in (b"\xfe\xff", b"\xff\xfe") for v in values):
            raise UnicodeDecodeError("utf-16-be", raw, 0, 2, "byte-order mark in UTF-16BE text")
        return "\x00".join(v.decode("utf-16-be", errors=errors) for v in values)
    if encoding == _ENC_UTF8:
        return raw.decode("utf-8", errors=errors)
    raise Id3Error(f"unknown ID3 text encoding byte {encoding}")


def _decode_utf16_with_bom(raw: bytes, errors: str, order: _ByteOrder) -> str:
    # v2.4 allows a BOM per null-separated value, and v2.3 requires one. Every string in a frame shares the byte order
    # the first BOM in the frame set, so a later BOM that disagrees is a conflict, not a new byte order.
    parts = []
    for chunk in _split_utf16(raw):
        text = chunk
        if chunk[:2] in (b"\xff\xfe", b"\xfe\xff"):
            bom_codec = "utf-16-le" if chunk[:2] == b"\xff\xfe" else "utf-16-be"
            if order.codec is not None and bom_codec != order.codec and errors == "strict":
                raise UnicodeDecodeError("utf-16", chunk, 0, 2, "conflicting byte-order mark")
            order.codec = order.codec or bom_codec
            text = chunk[2:]
        elif errors == "strict" and order.codec is None:
            # An empty first field has no BOM either, and the byte order is still unknown, so it is malformed too.
            raise UnicodeDecodeError("utf-16", chunk, 0, min(2, len(chunk)), "missing byte-order mark")
        parts.append(text.decode(order.codec or "utf-16-le", errors=errors))
    return "\x00".join(parts)


def _split_utf16(raw: bytes) -> list[bytes]:
    chunks, start = [], 0
    for i in range(0, len(raw) - 1, 2):
        if raw[i : i + 2] == b"\x00\x00":
            chunks.append(raw[start:i])
            start = i + 2
    chunks.append(raw[start:])
    return chunks


def _terminator(encoding: int) -> bytes:
    return b"\x00\x00" if encoding in (_ENC_UTF16, _ENC_UTF16BE) else b"\x00"


def _split_terminated(raw: bytes, encoding: int) -> tuple[bytes, bytes]:
    if encoding in (_ENC_UTF16, _ENC_UTF16BE):
        for i in range(0, len(raw) - 1, 2):
            if raw[i : i + 2] == b"\x00\x00":
                return raw[:i], raw[i + 2 :]
        return raw, b""
    head, _sep, tail = raw.partition(b"\x00")
    return head, tail


def _split_description(raw: bytes, encoding: int, errors: str) -> tuple[bytes, bytes]:
    """Split a description off its terminator. A strict read requires the terminator; a lenient read keeps the old split."""
    if errors == "strict":
        return _split_required_terminator(raw, encoding)
    return _split_terminated(raw, encoding)


def _split_required_terminator(raw: bytes, encoding: int) -> tuple[bytes, bytes]:
    """Split at the encoding's terminator, raising when the frame has none.

    _split_terminated returns the whole input when no terminator is present, which
    would let a damaged GEOB field swallow the payload. A GEOB field must end with
    its terminator, so a missing one raises ValueError for the decoder to report.
    """
    head, tail = _split_terminated(raw, encoding)
    terminator_len = 2 if encoding in (_ENC_UTF16, _ENC_UTF16BE) else 1
    if len(head) + terminator_len > len(raw):
        raise ValueError("frame field has no terminator")
    return head, tail
