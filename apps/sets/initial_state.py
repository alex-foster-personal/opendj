"""`initial_state.json`: control values at REC start (private-path-redacted section 6).

The snapshot is a plain JSON object keyed by control id. It is refused when a
required control is missing rather than filled with invented defaults.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from apps.sets.control_ids import initial_state_control_ids

INITIAL_STATE_FILENAME: Final[str] = "initial_state.json"

ControlValue = bool | int | float | str | None


class IncompleteInitialStateError(ValueError):
    """A snapshot lacks required controls or holds a value JSON cannot carry."""

    def __init__(self, message: str, *, missing: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.missing = missing


def _check(state: Mapping[str, object]) -> dict[str, ControlValue]:
    missing = tuple(c for c in initial_state_control_ids() if c not in state)
    if missing:
        raise IncompleteInitialStateError(
            f"initial state is missing required controls: {', '.join(missing)}", missing=missing
        )
    checked: dict[str, ControlValue] = {}
    for control, value in state.items():
        if not isinstance(control, str):
            raise IncompleteInitialStateError(f"control id must be a string: {control!r}")
        if value is not None and not isinstance(value, bool | int | float | str):
            raise IncompleteInitialStateError(f"{control}: value is not JSON-safe: {value!r}")
        if isinstance(value, float) and not math.isfinite(value):
            raise IncompleteInitialStateError(f"{control}: value is not finite: {value!r}")
        checked[control] = value
    return checked


def write_initial_state(path: Path, state: Mapping[str, object]) -> Path:
    """Write ``state`` as a JSON object keyed by control id; refuse incomplete snapshots."""
    checked = _check(state)
    path.write_text(json.dumps(checked, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    return path


def read_initial_state(path: Path) -> dict[str, ControlValue]:
    """Read and validate a snapshot written by :func:`write_initial_state`."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise IncompleteInitialStateError(f"{path.name} must hold a JSON object")
    return _check(data)
