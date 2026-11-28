"""NOWPLAY-16837: the venue display settings, persisted as ``<state_dir>/remote-display.json`` (issue #15742).

``load`` gives the ``DisplaySettings`` defaults when the file is absent and raises
``DisplaySettingsFileError`` when it is malformed (bad JSON, not an object, an unknown key,
or a value ``DisplaySettings`` refuses); it never falls back to defaults over a bad file.
A file missing some keys loads with the defaults for those keys. ``save`` writes atomically
(tmp, fsync, replace) and owner-only.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, fields
from pathlib import Path
from typing import Final

from apps.shared.private_files import restrict_to_owner
from apps.webui.server.now_playing_display import DisplaySettings

DISPLAY_SETTINGS_FILE: Final = "remote-display.json"
_FIELD_NAMES: Final = frozenset(field.name for field in fields(DisplaySettings))


class DisplaySettingsFileError(ValueError):
    """``remote-display.json`` exists but cannot be read as ``DisplaySettings``."""


def settings_path(state_dir: Path) -> Path:
    return state_dir / DISPLAY_SETTINGS_FILE


def load(state_dir: Path) -> DisplaySettings:
    """The stored settings, or the defaults when no file exists yet."""
    path = settings_path(state_dir)
    if not path.exists():
        return DisplaySettings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise DisplaySettingsFileError(f"{path}: not valid JSON ({error})") from error
    if not isinstance(data, dict):
        raise DisplaySettingsFileError(f"{path}: expected a JSON object, got {type(data).__name__}")
    unknown = sorted(set(data) - _FIELD_NAMES)
    if unknown:
        raise DisplaySettingsFileError(f"{path}: unknown keys {unknown}")
    try:
        return DisplaySettings(**data)
    except (TypeError, ValueError) as error:
        raise DisplaySettingsFileError(f"{path}: {error}") from error


def save(state_dir: Path, settings: DisplaySettings) -> None:
    """Write ``settings`` atomically, owner-only."""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = settings_path(state_dir)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    restrict_to_owner(tmp)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(settings), indent=2, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    restrict_to_owner(path)
