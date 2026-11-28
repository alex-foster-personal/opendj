"""Auto-REC settings stored beside the recordings (issue #10375).

``silence_stop_min`` is the opt-in auto-stop: stop a recording after that many minutes with no
audible deck (VirtualDJ and djay automatic recording, behaviour mimicked). Off (None) by default.
This module only stores the setting in ``<sets root>/recorder-auto.json``; nothing here stops a
recording.

Requirements (mini-PRD):
  / No file reads as the defaults; a corrupt file raises naming it, never the defaults.
    [if] invalid JSON in recorder-auto.json loads as silence_stop_min None [then] broken
  / silence_stop_min is None or a whole number of minutes from 1 to 240.
    [if] 0 or 241 is saved [then] broken
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from apps.shared.atomic_text import write_atomic

RECORDER_AUTO_FILE = "recorder-auto.json"
SILENCE_STOP_MIN_RANGE = (1, 240)


class RecorderAutoConfigError(ValueError):
    """recorder-auto.json is unreadable, or a value is outside its domain."""


@dataclass(frozen=True)
class RecorderAutoConfig:
    silence_stop_min: int | None = None

    def __post_init__(self) -> None:
        value = self.silence_stop_min
        if value is None:
            return
        low, high = SILENCE_STOP_MIN_RANGE
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise RecorderAutoConfigError(
                f"silence_stop_min must be null or a whole number of minutes from {low} to {high}, got {value!r}"
            )


def config_path(sets_root: Path) -> Path:
    return sets_root / RECORDER_AUTO_FILE


def load(sets_root: Path) -> RecorderAutoConfig:
    """The stored config; the defaults when no file exists. A corrupt file raises naming it."""
    path = config_path(sets_root)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return RecorderAutoConfig()
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RecorderAutoConfigError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict) or set(raw) - {"silence_stop_min"}:
        raise RecorderAutoConfigError(f"{path} must be an object with only silence_stop_min")
    try:
        return RecorderAutoConfig(silence_stop_min=raw.get("silence_stop_min"))
    except RecorderAutoConfigError as exc:
        raise RecorderAutoConfigError(f"{path}: {exc}") from exc


def save(sets_root: Path, config: RecorderAutoConfig) -> RecorderAutoConfig:
    """Write the config atomically under the sets root and return it."""
    sets_root.mkdir(parents=True, exist_ok=True)
    write_atomic(config_path(sets_root), json.dumps(asdict(config), indent=2, sort_keys=True) + "\n")
    return config
