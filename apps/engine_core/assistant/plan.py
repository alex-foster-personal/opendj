"""OJ's plan: the checklist for the task in hand, kept by the engine and shown in the panel.

One plan per machine (``<data dir>/oj-plan.json``): a title and ordered
steps, each ``pending``, ``in_progress``, ``done``, ``skipped`` or
``failed``. OJ replaces the whole list each time it updates it (its steps
keep their ids), so the plan is always what OJ last said it is. A step may
carry a ``command`` (one ``opendj`` verb line, e.g. ``stem_mute 2 vocal
true``) and a ``due`` point (a track and a position in it, or a UTC time);
the duty running the set does each due step when it falls due, under the
same approval ticks, and ticks it off with what happened.

Mimicked: Claude Code's todo list (the agent rewrites the whole list, one
step in progress at a time, shown to the user as a checklist).
"""

from __future__ import annotations

import json
import os
import shlex
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, get_args

from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import InvocationError, parse_invocation

PLAN_FILENAME: str = "oj-plan.json"
MAX_STEPS: int = 100
MAX_TEXT_CHARS: int = 300
StepState = Literal["pending", "in_progress", "done", "skipped", "failed"]
STEP_STATES: tuple[str, ...] = get_args(StepState)
EMPTY_PLAN: dict[str, Any] = {"title": None, "steps": [], "updated_at": None}


class PlanError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def plan_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / PLAN_FILENAME


def read_plan(data_dir: Path | str) -> dict[str, Any]:
    path = plan_path(data_dir)
    if not path.exists():
        return dict(EMPTY_PLAN)
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or not isinstance(plan.get("steps"), list):
        raise PlanError("plan_damaged", f"{path.name} is not a plan; refusing to overwrite it")
    return plan


def _write(data_dir: Path | str, plan: dict[str, Any]) -> dict[str, Any]:
    path = plan_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(plan, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)
    return plan


def command_order(command: str) -> dict[str, Any]:
    """The AGENT-03 order for one verb line; a line the CLI cannot parse is refused when the plan is written."""
    try:
        return single(parse_invocation(shlex.split(command)))
    except (InvocationError, ValueError) as exc:
        raise PlanError("invalid_arguments", f"command {command!r}: {exc}") from exc


def _due(raw: Any) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise PlanError("invalid_arguments", "due must be {track, at_ms} or {at}")
    if isinstance(raw.get("track"), str) and isinstance(raw.get("at_ms"), int | float) and raw["at_ms"] >= 0:
        return {"track": raw["track"], "at_ms": float(raw["at_ms"])}
    if isinstance(raw.get("at"), str) and raw["at"].endswith("Z"):
        return {"at": raw["at"]}
    raise PlanError("invalid_arguments", "due must be {track: stable_id, at_ms: >= 0} or {at: ISO UTC time ending Z}")


def _step(raw: Any, step_id: int, old: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    if not isinstance(raw, Mapping) or not isinstance(raw.get("text"), str) or not raw["text"].strip():
        raise PlanError("invalid_arguments", "every step needs text")
    state = raw.get("state", "pending")
    if state not in STEP_STATES:
        raise PlanError("invalid_arguments", f"state must be one of {STEP_STATES}, got {state!r}")
    command = raw.get("command")
    if command is not None:
        if not isinstance(command, str) or not command.strip():
            raise PlanError("invalid_arguments", "command must be one opendj verb line")
        command_order(command)
    previous = old.get(step_id, {})
    return {
        "id": step_id,
        "text": raw["text"].strip()[:MAX_TEXT_CHARS],
        "state": state,
        "command": command,
        "due": _due(raw.get("due")),
        "note": raw.get("note", previous.get("note")),
        "updated_at": _now() if previous.get("state") != state else previous.get("updated_at", _now()),
    }


def write_plan(data_dir: Path | str, title: Any, steps: Any) -> dict[str, Any]:
    """Replace the plan; a step that names an existing id keeps it, a new one gets the next id."""
    if not isinstance(steps, list) or len(steps) > MAX_STEPS:
        raise PlanError("invalid_arguments", f"steps must be a list of at most {MAX_STEPS}")
    old_plan = read_plan(data_dir)
    old = {int(s["id"]): s for s in old_plan["steps"]}
    next_id = max(old, default=0) + 1
    built: list[dict[str, Any]] = []
    for raw in steps:
        given = raw.get("id") if isinstance(raw, Mapping) else None
        if isinstance(given, int) and given in old:
            step_id = given
        else:
            step_id, next_id = next_id, next_id + 1
        built.append(_step(raw, step_id, old))
    clean_title = title.strip()[:MAX_TEXT_CHARS] if isinstance(title, str) and title.strip() else None
    return _write(data_dir, {"title": clean_title, "steps": built, "updated_at": _now()})


def tick(data_dir: Path | str, step_id: int, state: Any, note: Any = None) -> dict[str, Any]:
    """Mark one step (the duty does this for a due step it ran)."""
    if state not in STEP_STATES:
        raise PlanError("invalid_arguments", f"state must be one of {STEP_STATES}, got {state!r}")
    plan = read_plan(data_dir)
    step = next((s for s in plan["steps"] if s["id"] == step_id), None)
    if step is None:
        raise PlanError("not_found", f"no plan step {step_id}")
    step["state"], step["updated_at"] = state, _now()
    if note is not None:
        step["note"] = str(note)[:MAX_TEXT_CHARS]
    plan["updated_at"] = _now()
    return _write(data_dir, plan)


def clear(data_dir: Path | str) -> dict[str, Any]:
    return _write(data_dir, {**EMPTY_PLAN, "updated_at": _now()})


def due_steps(
    steps: Sequence[Mapping[str, Any]], playing: Mapping[str, float], now_iso: str
) -> list[Mapping[str, Any]]:
    """Pending steps with a command whose point has come: the track plays at or past at_ms, or the time passed.

    ``playing`` maps each playing track's stable_id to its position in ms. Pure: no I/O.
    """
    due: list[Mapping[str, Any]] = []
    for step in steps:
        point = step.get("due")
        if step.get("state") != "pending" or not step.get("command") or not point:
            continue
        if ("track" in point and playing.get(point["track"], -1.0) >= point["at_ms"]) or (
            "at" in point and point["at"] <= now_iso
        ):
            due.append(step)
    return due


__all__ = ["STEP_STATES", "PlanError", "clear", "command_order", "due_steps", "read_plan", "tick", "write_plan"]
