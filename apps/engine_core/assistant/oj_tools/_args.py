"""Argument checks shared by the OJ tool modules; each failure is ``invalid_arguments``.

A model sends JSON, so ``True`` would pass ``isinstance(value, int)``; these
checks refuse booleans wherever a number is asked for.
"""

from __future__ import annotations

from typing import Any, Literal

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.opendj_cli.kinds import DECK_VALUES


def _refuse(name: str, wanted: str, value: Any) -> ToolFailure:
    return ToolFailure("invalid_arguments", f"{name} must be {wanted}, got {value!r}")


def text_arg(args: dict[str, Any], name: str, *, required: bool = False) -> str | None:
    """A non-empty string argument, or None when it is optional and absent."""
    value = args.get(name)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _refuse(name, "a non-empty string", value)
    return value


def number_arg(args: dict[str, Any], name: str, *, low: float, high: float) -> float | None:
    """An optional number within [low, high], or None when absent."""
    value = args.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise _refuse(name, f"a number from {low:g} to {high:g}", value)
    return float(value)


def int_arg(args: dict[str, Any], name: str, *, low: int, high: int, default: int | None = None) -> int | None:
    """An optional whole number within [low, high], or ``default`` when absent."""
    value = args.get(name)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise _refuse(name, f"a whole number from {low} to {high}", value)
    return value


def required_int_arg(args: dict[str, Any], name: str, *, low: int, high: int) -> int:
    """A required whole number within [low, high]; ``invalid_arguments`` when absent."""
    value = int_arg(args, name, low=low, high=high)
    if value is None:
        raise ToolFailure("invalid_arguments", f"{name} is required: a whole number from {low} to {high}")
    return value


def required_deck(args: dict[str, Any]) -> int:
    """A required deck number within ``DECK_VALUES``; ``invalid_arguments`` when absent."""
    low, high = min(DECK_VALUES), max(DECK_VALUES)
    return required_int_arg(args, "deck", low=low, high=high)


def bool_arg(
    args: dict[str, Any],
    name: str,
    *,
    phrasing: Literal["required", "must"] = "required",
) -> bool:
    """A required boolean argument; rejects non-bool including missing/None."""
    value = args.get(name)
    if not isinstance(value, bool):
        if phrasing == "required":
            raise ToolFailure("invalid_arguments", f"{name} is required: true or false, got {value!r}")
        raise ToolFailure("invalid_arguments", f"{name} must be true or false, got {value!r}")
    return value
