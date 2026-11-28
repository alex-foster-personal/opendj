"""Tests for :mod:`apps.now_playing.webhook_sign`, the webhook body and signature."""

from __future__ import annotations

import re

import pytest

from apps.now_playing.webhook_sign import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    encode_body,
    signed_headers,
    validate_hook_url,
    verify,
)

SECRET = "unit-test-hook-key"
ANSWER = {"track": {"title": "Opener", "artist": "Artist One", "bpm": 124.0}, "previous": [], "stale": False}


def test_a_signed_body_verifies_and_any_change_does_not() -> None:
    """[if] a body is signed then verified with the same secret and bytes [then] True, and one changed byte or timestamp gives False, [else stop]."""
    body = encode_body(ANSWER)
    headers = signed_headers(SECRET, body, 1_763_350_000)
    assert verify(SECRET, body, headers) is True
    tampered = bytearray(body)
    tampered[5] ^= 0x01
    assert verify(SECRET, bytes(tampered), headers) is False
    assert verify(SECRET, body, headers | {TIMESTAMP_HEADER: "1763350001"}) is False
    assert verify("another-secret", body, headers) is False


def test_encoding_is_stable_and_the_signature_is_sha256_hex() -> None:
    """[if] the same answer is encoded twice [then] the bytes match and the signature is sha256= plus 64 hex, [else stop]."""
    reordered = dict(reversed(list(ANSWER.items())))
    assert encode_body(ANSWER) == encode_body(ANSWER) == encode_body(reordered)
    headers = signed_headers(SECRET, encode_body(ANSWER), 1_763_350_000)
    assert re.fullmatch(r"sha256=[0-9a-f]{64}", headers[SIGNATURE_HEADER])
    assert headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("url", ["ftp://x", "file:///etc/passwd"])
def test_a_non_http_hook_url_is_refused(url: str) -> None:
    """[if] the hook URL is ftp://x or file:///etc/passwd [then] validate_hook_url raises ValueError, [else stop]."""
    with pytest.raises(ValueError):
        validate_hook_url(url)


def test_an_https_hook_url_passes() -> None:
    """[if] the hook URL is https://example.test/hook [then] validate_hook_url accepts it, [else stop]."""
    assert validate_hook_url("https://example.test/hook") == "https://example.test/hook"
