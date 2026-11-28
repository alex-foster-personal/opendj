"""AES-GCM sealing and the wire clock transform for the B2B Link relay."""

from __future__ import annotations

import base64
import json
import math
import os
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from apps.b2b_sync.link_relay_config import CFG, RelayWireError


# ---------------------------------------------------------------- sealing

_KEY_INFO = b"opendj-b2b relay v1"
_REQUEST_AAD = b"opendj-b2b relay request "
_ANSWER_AAD = b"opendj-b2b relay answer "


def relay_key(token: str) -> bytes:
    if not token:
        raise ValueError("the relay key needs the pairing token")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_KEY_INFO).derive(token.encode())


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def seal(key: bytes, payload: dict[str, Any], aad: bytes) -> tuple[dict[str, str], bytes]:
    """``({"n", "c"}, nonce)``: the envelope and the nonce an answer must bind."""
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, json.dumps(payload, separators=(",", ":")).encode(), aad)
    return {"n": _b64(nonce), "c": _b64(sealed)}, nonce


def unseal(key: bytes, envelope: object, aad: bytes) -> tuple[dict[str, Any], bytes]:
    if (
        not isinstance(envelope, dict)
        or not isinstance(envelope.get("n"), str)
        or not isinstance(envelope.get("c"), str)
    ):
        raise RelayWireError("a relay frame is {n, c} strings")
    try:
        nonce = _unb64(envelope["n"])
        plain = AESGCM(key).decrypt(nonce, _unb64(envelope["c"]), aad)
    except (InvalidTag, ValueError) as exc:
        raise RelayWireError("relay frame failed authentication (wrong pairing, tampered or replayed)") from exc
    payload = json.loads(plain)
    if not isinstance(payload, dict):
        raise RelayWireError("a relay payload is a JSON object")
    return payload, nonce


def request_aad(path: str) -> bytes:
    return _REQUEST_AAD + path.encode()


def answer_aad(request_nonce: bytes) -> bytes:
    return _ANSWER_AAD + request_nonce


# ---------------------------------------------------------------- the wire clock


@dataclass(frozen=True)
class WireClock:
    """What this laptop stamps on the relay wire: its Link time, or (test rigs) a known transform."""

    offset_us: float = 0.0
    skew_ppm: float = 0.0
    ref_us: float = 0.0

    @property
    def injected(self) -> bool:
        return self.offset_us != 0.0 or self.skew_ppm != 0.0

    def stamp(self, local_us: float) -> float:
        return local_us + self.offset_us + (local_us - self.ref_us) * self.skew_ppm * 1e-6

    def tempo(self, bpm: float) -> float:
        """The same physical tempo counted in wire microseconds."""
        return bpm / (1.0 + self.skew_ppm * 1e-6)

    @classmethod
    def from_env(cls, raw: str | None, ref_us: float) -> WireClock:
        if raw is None or raw == "":
            return cls()
        try:
            offset_s, skew_ppm = (float(part) for part in raw.split(","))
        except ValueError as exc:
            raise ValueError(f"{CFG.INJECT_ENV} must be '<offset_s>,<skew_ppm>', got {raw!r}") from exc
        if not (math.isfinite(offset_s) and math.isfinite(skew_ppm)) or abs(skew_ppm) > 1000:
            raise ValueError(f"{CFG.INJECT_ENV} out of range: {raw!r}")
        return cls(offset_us=offset_s * 1e6, skew_ppm=skew_ppm, ref_us=ref_us)
