"""Now-playing webhook body and signature (#10344), pure.

Mimics the GitHub and Stripe conventions: the body is JSON, and
``X-OpenDJ-Signature: sha256=<hex>`` is the HMAC-SHA256 of
``"<timestamp>.<body>"`` under the hook's secret, with the timestamp sent as
``X-OpenDJ-Timestamp``. A receiver recomputes it over the exact bytes it got.
The body is sorted-key compact JSON, so one answer always encodes to the same
bytes. Sending, retries and scheduling live elsewhere; the secret is never
logged or stored here.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

SIGNATURE_HEADER = "X-OpenDJ-Signature"
TIMESTAMP_HEADER = "X-OpenDJ-Timestamp"
SIGNATURE_PREFIX = "sha256="
_ALLOWED_SCHEMES = frozenset({"http", "https"})


def encode_body(answer: Mapping[str, Any]) -> bytes:
    """The resolver answer as sorted-key compact UTF-8 JSON."""
    return json.dumps(answer, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _signature(secret: str, body: bytes, timestamp: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return SIGNATURE_PREFIX + digest.hexdigest()


def signed_headers(secret: str, body: bytes, timestamp: int) -> dict[str, str]:
    """Headers for one delivery of ``body`` sent at ``timestamp`` (Unix seconds)."""
    stamp = str(int(timestamp))
    return {
        "Content-Type": "application/json",
        TIMESTAMP_HEADER: stamp,
        SIGNATURE_HEADER: _signature(secret, body, stamp),
    }


def verify(secret: str, body: bytes, headers: Mapping[str, str]) -> bool:
    """True when ``headers`` carry a valid signature of ``body``; compared in constant time."""
    stamp = headers.get(TIMESTAMP_HEADER)
    given = headers.get(SIGNATURE_HEADER)
    if not isinstance(stamp, str) or not isinstance(given, str) or not stamp.isdigit():
        return False
    return hmac.compare_digest(given, _signature(secret, body, stamp))


def validate_hook_url(url: str) -> str:
    """``url`` unchanged when it is an http or https URL with a host, else ValueError."""
    parts = urlsplit(url)
    if parts.scheme not in _ALLOWED_SCHEMES or not parts.netloc:
        raise ValueError(f"webhook URL must be http or https with a host, got scheme {parts.scheme!r}")
    return url
