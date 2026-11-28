"""NOWP streaming config: the now-playing file path and the OBS WebSocket fields (issue #15401).

The Settings > Performance > Streaming section reads and edits these through
``GET``/``PUT /api/v1/now-playing/config``. The store is ``now-playing.json``
under the sets root, the file #10338 names; #10338 adds the text-file writer
and #10342 wires ``ObsWebSocketClient`` to these fields. The OBS password is
write-only: it is stored, never returned and never logged.

Requirements:
- ✔︎ ✅ 🎯 ``load_config`` returns defaults for a missing file and fails loud on a malformed one.
    [if] the file is missing and any field is not None [then ⛔️]
    [if] the file is not a JSON object and load returns defaults [then ⛔️]
    [if] the file carries an unknown key and load succeeds [then ⛔️]
- ✔︎ ✅ 🎯 ``apply_update`` changes only the keys present and validates them.
    [if] an update naming only obs_url changes file_path [then ⛔️]
    [if] obs_url without ws:// or wss:// is accepted [then ⛔️]
    [if] a file_path whose parent is missing is accepted, or the parent is created [then ⛔️]
- ✔︎ ✅ 🎯 ``save_config`` replaces the file atomically.
    [if] the write does not go through os.replace [then ⛔️]
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

CONFIG_FILENAME = "now-playing.json"
_OBS_URL_SCHEMES = ("ws://", "wss://")
#: The update key for each stored field (the HTTP body says ``password``).
_UPDATE_KEYS = {
    "file_path": "file_path",
    "obs_url": "obs_url",
    "obs_input_name": "obs_input_name",
    "password": "obs_password",
}


class StreamingConfigError(ValueError):
    """A value the config refuses; the message names the field."""


@dataclass(frozen=True)
class StreamingConfig:
    file_path: str | None = None
    obs_url: str | None = None
    obs_input_name: str | None = None
    obs_password: str | None = None


def config_path(root: Path) -> Path:
    return root / CONFIG_FILENAME


def load_config(root: Path) -> StreamingConfig:
    path = config_path(root)
    if not path.exists():
        return StreamingConfig()
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise StreamingConfigError(f"{path} must hold a JSON object")
    known = {f.name for f in fields(StreamingConfig)}
    unknown = set(raw) - known
    if unknown:
        raise StreamingConfigError(f"{path} has unknown keys {sorted(unknown)}")
    for key, value in raw.items():
        if value is not None and not isinstance(value, str):
            raise StreamingConfigError(f"{path}: {key} must be a string or null")
    return StreamingConfig(**raw)


def save_config(root: Path, cfg: StreamingConfig) -> None:
    root.mkdir(parents=True, exist_ok=True)
    path = config_path(root)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(cfg), indent=2), encoding="utf-8")
    os.replace(tmp, path)


def apply_update(cfg: StreamingConfig, changes: Mapping[str, str | None]) -> StreamingConfig:
    """Apply only the keys present; ``None`` or ``''`` clears a field."""
    updates: dict[str, str | None] = {}
    for key, value in changes.items():
        if key not in _UPDATE_KEYS:
            raise StreamingConfigError(f"{key}: not a streaming config field")
        updates[_UPDATE_KEYS[key]] = _validated(key, value)
    return replace(cfg, **updates)


def _validated(key: str, value: str | None) -> str | None:
    if value is None or value.strip() == "":
        return None
    if key == "obs_url":
        url = value.strip()
        if not url.startswith(_OBS_URL_SCHEMES):
            raise StreamingConfigError("obs_url must start with ws:// or wss://")
        return url
    if key == "file_path":
        path = Path(value.strip())
        if not path.is_absolute():
            raise StreamingConfigError("file_path must be an absolute path")
        if not path.parent.is_dir():
            raise StreamingConfigError(f"file_path folder {path.parent} does not exist")
        return str(path)
    if key == "obs_input_name":
        return value.strip()
    if key == "password":
        return value
    raise StreamingConfigError(f"{key}: not a streaming config field")
