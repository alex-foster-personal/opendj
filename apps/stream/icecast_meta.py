"""Icecast admin metadata helpers (updinfo vs in-band Ogg, issue #15200)."""

from __future__ import annotations

from typing import Literal
from urllib.parse import quote, urlencode

MetadataMode = Literal["updinfo", "in_band"]
_INBAND_FORMATS = frozenset({"ogg", "opus"})


def song_text(artist: str, title: str, *, hidden: bool) -> str:
    return "ID - ID" if hidden else f"{artist} - {title}"


def metadata_request_path(mount: str, song: str) -> str:
    query = urlencode({"mount": mount, "mode": "updinfo", "song": song}, quote_via=quote)
    return "/admin/metadata?" + query


def metadata_mode_for_format(format: str) -> MetadataMode:
    return "in_band" if format in _INBAND_FORMATS else "updinfo"


def should_send_updinfo(format: str) -> bool:
    return metadata_mode_for_format(format) == "updinfo"


__all__ = [
    "MetadataMode",
    "metadata_mode_for_format",
    "metadata_request_path",
    "should_send_updinfo",
    "song_text",
]
