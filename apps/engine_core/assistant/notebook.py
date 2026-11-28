"""OJ's notebook: a feedback log of record and a small per-machine memory.

Both are JSON files in the engine's data dir, written atomically, read on
every call (so an agent's change shows on OJ's next message with no restart):

- ``oj-feedback.json``: every improvement or complaint he voices to OJ, with
  his exact words, what OJ was doing, and a state agents move along
  (``new`` -> ``filed`` -> ``built`` -> ``in_app``). Agents poll it on a
  schedule, like crash reports, and build from it.
- ``oj-memory.json``: short notes OJ reads at the start of every chat (his
  preferences, how he likes sets built) and adds to when he says so.

OJ says it logged or remembered something only when the write returned.

Mimicked: Claude Code's per-machine memory file (read at session start,
appended by the agent on request, plain text) and an issue tracker's states
for the log.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, get_args

# ----- configuration ------------------------------------------------------
FEEDBACK_FILENAME: str = "oj-feedback.json"
MEMORY_FILENAME: str = "oj-memory.json"
MAX_WORDS_CHARS: int = 4000
MAX_CONTEXT_CHARS: int = 1000
MAX_NOTE_CHARS: int = 500
#: Memory rides every system prompt, so it stays small.
MAX_MEMORY_NOTES: int = 50

FeedbackKind = Literal["feature", "complaint", "bug"]
FeedbackState = Literal["new", "filed", "built", "in_app", "declined"]
FEEDBACK_KINDS: tuple[str, ...] = get_args(FeedbackKind)
FEEDBACK_STATES: tuple[str, ...] = get_args(FeedbackState)


class NotebookError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# ----- file store ---------------------------------------------------------
def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _read(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise NotebookError("notebook_damaged", f"{path.name} is not a list; refusing to overwrite it")
    return rows


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=1, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, path)


def _text(value: Any, name: str, limit: int, *, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise NotebookError("invalid_arguments", f"{name} must be non-empty text")
    if len(value) > limit:
        raise NotebookError("invalid_arguments", f"{name} is longer than {limit} characters")
    return value.strip()


def _next_id(rows: Sequence[dict[str, Any]]) -> int:
    return max((int(row["id"]) for row in rows), default=0) + 1


# ----- feedback log -------------------------------------------------------
def feedback_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / FEEDBACK_FILENAME


def feedback_add(data_dir: Path | str, *, words: Any, context: Any, kind: Any) -> dict[str, Any]:
    """Log one thing he said, verbatim; answers the stored entry."""
    if kind not in FEEDBACK_KINDS:
        raise NotebookError("invalid_arguments", f"kind must be one of {FEEDBACK_KINDS}, got {kind!r}")
    path = feedback_path(data_dir)
    rows = _read(path)
    at = _now()
    entry = {
        "id": _next_id(rows),
        "at": at,
        "words": _text(words, "words", MAX_WORDS_CHARS),
        "context": _text(context, "context", MAX_CONTEXT_CHARS, required=False),
        "kind": kind,
        "state": "new",
        "note": None,
        "updated_at": at,
    }
    rows.append(entry)
    _write(path, rows)
    return entry


def feedback_list(data_dir: Path | str, *, since: str | None = None, state: str | None = None) -> list[dict[str, Any]]:
    """Entries logged or moved at or after ``since`` (ISO UTC), optionally in one state, oldest first."""
    if state is not None and state not in FEEDBACK_STATES:
        raise NotebookError("invalid_arguments", f"state must be one of {FEEDBACK_STATES}, got {state!r}")
    rows = _read(feedback_path(data_dir))
    return [
        row
        for row in rows
        if (since is None or row["updated_at"] >= since) and (state is None or row["state"] == state)
    ]


def feedback_set_state(data_dir: Path | str, entry_id: int, *, state: Any, note: Any = None) -> dict[str, Any]:
    """Move one entry along (filed, built, in his app, declined) with an optional note such as a PR link."""
    if state not in FEEDBACK_STATES:
        raise NotebookError("invalid_arguments", f"state must be one of {FEEDBACK_STATES}, got {state!r}")
    path = feedback_path(data_dir)
    rows = _read(path)
    entry = next((row for row in rows if row["id"] == entry_id), None)
    if entry is None:
        raise NotebookError("not_found", f"no feedback entry {entry_id}")
    entry["state"] = state
    entry["note"] = _text(note, "note", MAX_NOTE_CHARS, required=False)
    entry["updated_at"] = _now()
    _write(path, rows)
    return entry


# ----- memory -------------------------------------------------------------
def memory_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / MEMORY_FILENAME


def memory_list(data_dir: Path | str) -> list[dict[str, Any]]:
    return _read(memory_path(data_dir))


def memory_add(data_dir: Path | str, *, text: Any) -> dict[str, Any]:
    path = memory_path(data_dir)
    rows = _read(path)
    if len(rows) >= MAX_MEMORY_NOTES:
        raise NotebookError("memory_full", f"memory holds {MAX_MEMORY_NOTES} notes; forget one first")
    note = {"id": _next_id(rows), "at": _now(), "text": _text(text, "text", MAX_NOTE_CHARS)}
    rows.append(note)
    _write(path, rows)
    return note


def memory_forget(data_dir: Path | str, note_id: int) -> dict[str, Any]:
    path = memory_path(data_dir)
    rows = _read(path)
    note = next((row for row in rows if row["id"] == note_id), None)
    if note is None:
        raise NotebookError("not_found", f"no memory note {note_id}")
    _write(path, [row for row in rows if row["id"] != note_id])
    return note


def memory_prompt(notes: Sequence[dict[str, Any]]) -> str:
    """The system prompt section OJ reads at the start of every chat; empty when there are no notes."""
    if not notes:
        return ""
    lines = "\n".join(f"- {' '.join(str(note['text']).split())}" for note in notes)
    return f"What you remember about him on this computer (your memory notes):\n{lines}"


__all__ = [
    "FEEDBACK_KINDS",
    "FEEDBACK_STATES",
    "NotebookError",
    "feedback_add",
    "feedback_list",
    "feedback_set_state",
    "memory_add",
    "memory_forget",
    "memory_list",
    "memory_prompt",
]
