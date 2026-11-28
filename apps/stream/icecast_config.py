"""Icecast source configuration with password redaction (STREAM-10349 part 1, issue #15199)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, cast

PASSWORD_PLACEHOLDER = "***"

IcecastFormat = Literal["mp3", "aac", "ogg", "opus"]
FORMAT_CONTENT_TYPES: dict[str, str] = {
    "mp3": "audio/mpeg",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
}

_STR_FIELDS = ("host", "mount", "user", "password", "format", "name", "description", "genre")
_INT_FIELDS = ("port", "bitrate")
_FIELDS = (*_STR_FIELDS, *_INT_FIELDS, "public")


class IcecastConfigRefused(ValueError):
    """Invalid Icecast configuration."""


@dataclass(frozen=True)
class IcecastConfig:
    host: str
    port: int
    mount: str
    user: str
    password: str = field(repr=False)
    format: IcecastFormat
    bitrate: int
    name: str
    description: str
    genre: str
    public: bool

    @property
    def content_type(self) -> str:
        return FORMAT_CONTENT_TYPES[self.format]

    @property
    def has_inband_metadata(self) -> bool:
        return self.format in {"ogg", "opus"}

    def public_dict(self) -> dict[str, Any]:
        return asdict(self) | {"password": PASSWORD_PLACEHOLDER if self.password else ""}


def _require_field_keys(raw: Mapping[str, Any]) -> None:
    missing = [k for k in _FIELDS if k not in raw]
    unknown = sorted(set(raw) - set(_FIELDS))
    if missing:
        raise IcecastConfigRefused(f"missing key: {missing[0]}")
    if unknown:
        raise IcecastConfigRefused(f"unknown key: {unknown[0]}")


def _require_field_types(raw: Mapping[str, Any]) -> None:
    for key in _STR_FIELDS:
        if not isinstance(raw[key], str):
            raise IcecastConfigRefused(f"{key} must be a string")
        if "\r" in raw[key] or "\n" in raw[key]:
            raise IcecastConfigRefused(f"{key} must not contain CR or LF")
    for key in _INT_FIELDS:
        if not isinstance(raw[key], int) or isinstance(raw[key], bool):
            raise IcecastConfigRefused(f"{key} must be an integer")
    if not isinstance(raw["public"], bool):
        raise IcecastConfigRefused("public must be a boolean")


def _require_field_values(raw: Mapping[str, Any]) -> None:
    if not raw["host"]:
        raise IcecastConfigRefused("host must not be empty")
    if not 1 <= raw["port"] <= 65535:
        raise IcecastConfigRefused("port must be 1..65535")
    mount = raw["mount"]
    if not mount.startswith("/") or len(mount) < 2 or any(c.isspace() or c in "?#" for c in mount):
        raise IcecastConfigRefused("mount must start with / and hold no whitespace, ? or #")
    if raw["bitrate"] <= 0:
        raise IcecastConfigRefused("bitrate must be positive")
    if raw["format"] not in FORMAT_CONTENT_TYPES:
        raise IcecastConfigRefused(f"format must be one of {sorted(FORMAT_CONTENT_TYPES)}")


def parse_icecast_config(raw: Mapping[str, Any]) -> IcecastConfig:
    _require_field_keys(raw)
    _require_field_types(raw)
    _require_field_values(raw)
    return IcecastConfig(**{k: raw[k] for k in _FIELDS} | {"format": cast(IcecastFormat, raw["format"])})


def config_fingerprint(config: IcecastConfig) -> str:
    return hashlib.sha256(json.dumps(asdict(config), sort_keys=True).encode()).hexdigest()


__all__ = [
    "FORMAT_CONTENT_TYPES",
    "PASSWORD_PLACEHOLDER",
    "IcecastConfig",
    "IcecastConfigRefused",
    "IcecastFormat",
    "config_fingerprint",
    "parse_icecast_config",
]
