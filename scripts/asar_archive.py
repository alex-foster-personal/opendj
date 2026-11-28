"""Read files from Electron ASAR archives without depending on Node."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import NoReturn

SHELL_STAMP_IN_ASAR = "dist/build-identity.json"


class AsarError(RuntimeError):
    """The archive is missing, malformed, or cannot provide a requested file."""


def _raise_asar(message: str, cause: BaseException | None = None) -> NoReturn:
    if cause is None:
        raise AsarError(message)
    raise AsarError(message) from cause


def _asar_integer(value: object, label: str) -> int:
    """Decode an ASAR header integer without allowing malformed values to escape."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        _raise_asar(f"{label} is not a non-negative integer")
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        _raise_asar(f"{label} is not a non-negative integer", exc)
    if result < 0:
        _raise_asar(f"{label} is not a non-negative integer")
    return result


def read_asar_file(asar: Path, inner: str) -> bytes:
    """Read one packed file from an Electron ``app.asar`` archive."""
    try:
        with asar.open("rb") as handle:
            prefix = handle.read(16)
            if len(prefix) < 16:
                _raise_asar(f"{asar} is too short to be an asar archive")
            _size_pickle_payload, header_pickle_size, _payload, json_size = struct.unpack("<4I", prefix)
            header_json = handle.read(json_size)
            if len(header_json) != json_size:
                _raise_asar(f"{asar} header is truncated")
            try:
                header = json.loads(header_json.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                _raise_asar(f"{asar} header is not JSON: {exc}", exc)
            node: object = header
            for part in inner.split("/"):
                files = node.get("files") if isinstance(node, dict) else None
                if not isinstance(files, dict) or part not in files:
                    _raise_asar(f"{inner} is not in {asar}")
                node = files[part]
            if not isinstance(node, dict) or "offset" not in node or "size" not in node:
                _raise_asar(f"{inner} in {asar} is not a packed file")
            if node.get("unpacked"):
                _raise_asar(f"{inner} in {asar} is unpacked; read it from app.asar.unpacked")
            offset = _asar_integer(node["offset"], f"{inner} offset")
            size = _asar_integer(node["size"], f"{inner} size")
            handle.seek(8 + header_pickle_size + offset)
            data = handle.read(size)
            if len(data) != size:
                _raise_asar(f"{inner} in {asar} is truncated")
            return data
    except AsarError:
        raise
    except (OSError, ValueError, OverflowError, struct.error) as exc:
        _raise_asar(f"cannot read {asar}: {exc}", exc)
