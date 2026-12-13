"""Compact storage form for the own waveform lane's band lists (ANALYSIS, disk).

A stored ``own_waveform.backfill`` record carried ``detail.{low,mid,high}`` as
JSON float lists of about 39,000 entries each, 810 KB per track. Every value is
``round(k / scale, 4)`` for a uint8 ``k`` (``_bands_payload_python`` in
``bands.py``): ``detail`` divides by the own peak full scale, ``preview`` by the
PWV6 tri scale 127. So a band stores losslessly as its bytes::

    {"enc": "u8b64", "scale": <divisor>, "n": <len>, "data": "<base64 bytes>"}

The ONE rule: packing only happens when decoding gives back the exact same
floats (checked value by value at pack time), so a band built some other way
(the native path rounding differently, a future scale) simply stays a list.
Readers never see the packed form: ``expand_payload`` runs where a stored
record is parsed (``AnalysisRecord.from_json``), and old float rows pass
through untouched.

Stdlib only, so ``apps.analysis.record`` can import it without numpy.

-Claude
"""

from __future__ import annotations

import base64
from functools import lru_cache
from typing import Any

ENC = "u8b64"
BAND_NAMES: tuple[str, ...] = ("low", "mid", "high")
# Section -> how its divisor is found. Resolved lazily: bands.py pulls numpy.
_SECTIONS: tuple[str, ...] = ("preview", "detail")


def section_scales() -> dict[str, float]:
    """Divisor per payload section, as ``build_waveform_payload`` uses them."""
    from apps.analysis_waveform.bands import _OWN_PEAK_FULL_SCALE, _TRI_SCALE

    return {"preview": float(_TRI_SCALE), "detail": float(_OWN_PEAK_FULL_SCALE)}


@lru_cache(maxsize=16)
def _table(scale: float) -> tuple[float, ...]:
    return tuple(round(k / scale, 4) for k in range(256))


@lru_cache(maxsize=16)
def _inverse(scale: float) -> dict[float, int] | None:
    table = _table(scale)
    inverse = {v: k for k, v in enumerate(table)}
    # Two bytes rounding to one float would make a band ambiguous: do not pack.
    return inverse if len(inverse) == 256 else None


def is_packed(band: Any) -> bool:
    return isinstance(band, dict) and band.get("enc") == ENC


# Divisors older producers used, tried after a section's current one. 255.0 is
# the pre-headroom own peak scale (own_waveform.backfill 1.0.0 and 1.4.0 detail,
# 1.0.0 preview); 127 is the PWV6 tri scale; 31 the PWAV mono scale.
LEGACY_SCALES: tuple[float, ...] = (255.0, 127.0, 31.0)


def pack_band(values: Any, scale: float | tuple[float, ...]) -> Any:
    """``values`` packed with the first candidate scale that round-trips exactly.

    ``scale`` is one divisor or an ordered tuple of them; the one used is
    recorded in the band's ``scale``. ``values`` come back unchanged when none fits.
    """
    if not isinstance(values, list) or not values:
        return values
    for candidate in (scale,) if isinstance(scale, (int, float)) else scale:
        packed = _pack_band_with(values, float(candidate))
        if packed is not None:
            return packed
    return values


def _pack_band_with(values: list[Any], scale: float) -> dict[str, Any] | None:
    inverse = _inverse(scale)
    if inverse is None:
        return None
    out = bytearray(len(values))
    for i, v in enumerate(values):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        k = inverse.get(v)
        if k is None:
            return None
        out[i] = k
    return {"enc": ENC, "scale": scale, "n": len(values), "data": base64.b64encode(bytes(out)).decode("ascii")}


def unpack_band(band: Any) -> Any:
    """A packed band as today's float list; anything else unchanged."""
    if not is_packed(band):
        return band
    raw = base64.b64decode(band["data"])
    if len(raw) != int(band["n"]):
        raise ValueError(f"packed waveform band holds {len(raw)} bytes, header says {band['n']}")
    table = _table(float(band["scale"]))
    return [table[k] for k in raw]


def pack_bands(block: Any, scale: float | tuple[float, ...]) -> Any:
    """One section (``{length, low, mid, high}``) with its bands packed."""
    if not isinstance(block, dict):
        return block
    return {k: (pack_band(v, scale) if k in BAND_NAMES else v) for k, v in block.items()}


def unpack_bands(block: Any) -> Any:
    if not isinstance(block, dict) or not any(is_packed(block.get(n)) for n in BAND_NAMES):
        return block
    return {k: (unpack_band(v) if k in BAND_NAMES else v) for k, v in block.items()}


def pack_payload(payload: Any) -> Any:
    """A tri waveform payload with preview and detail packed (copy; input untouched)."""
    if not isinstance(payload, dict) or payload.get("kind") != "tri":
        return payload
    scales = section_scales()
    out = dict(payload)
    for section in _SECTIONS:
        if section in out:
            candidates = (scales[section], *(s for s in LEGACY_SCALES if s != scales[section]))
            out[section] = pack_bands(out[section], candidates)
    return out


def expand_payload(payload: Any) -> Any:
    """A waveform payload as readers have always seen it (packed or old floats)."""
    if not isinstance(payload, dict):
        return payload
    if not any(
        isinstance(payload.get(s), dict) and any(is_packed(payload[s].get(n)) for n in BAND_NAMES) for s in _SECTIONS
    ):
        return payload
    out = dict(payload)
    for section in _SECTIONS:
        if section in out:
            out[section] = unpack_bands(out[section])
    return out


def expand_detail(payload: Any) -> Any:
    """The ``detail`` section of a waveform payload as float lists."""
    return unpack_bands(payload.get("detail")) if isinstance(payload, dict) else None


def pack_record_lanes(data: dict[str, Any], lane: str = "waveform") -> bool:
    """Pack ``data['lanes'][lane]['payload']`` in place. True when it changed."""
    block = (data.get("lanes") or {}).get(lane)
    if not isinstance(block, dict):
        return False
    payload = block.get("payload")
    packed = pack_payload(payload)
    if packed is payload or packed == payload:
        return False
    block["payload"] = packed
    return True


__all__ = [
    "ENC",
    "expand_detail",
    "expand_payload",
    "is_packed",
    "pack_band",
    "pack_bands",
    "pack_payload",
    "pack_record_lanes",
    "section_scales",
    "unpack_band",
    "unpack_bands",
]
