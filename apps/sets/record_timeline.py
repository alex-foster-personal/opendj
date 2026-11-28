"""Timeline JSONL sink for set recording sessions."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .state import Event


class TimelineCorruptionError(Exception):
    """Invalid JSON on a non-trailing timeline row."""


class TimelineJsonl:
    """Append-only JSONL writer for a session.

    Each event is one ``json.dumps`` line with ``\\n``. Writes flush so
    the file survives a crash mid-session. Readers reject malformed middle
    rows; only the final non-blank line may be invalid JSON (crash tail).
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def append(self, event: Event) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event.to_dict(), separators=(",", ":"), sort_keys=True)
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.write("\n")
            fh.flush()

    def _nonblank_lines(self) -> list[str]:
        if not self.path.exists():
            return []
        lines: list[str] = []
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if stripped:
                    lines.append(stripped)
        return lines

    def _corruption(
        self,
        line_number: int,
        exc: json.JSONDecodeError | None = None,
    ) -> TimelineCorruptionError:
        detail = f"timeline corruption at line {line_number} in {self.path.name}"
        if exc is not None:
            detail = f"{detail}: {exc.msg}"
        return TimelineCorruptionError(detail)

    def validate(self) -> None:
        """Reject middle-row JSON syntax errors; allow a malformed final line."""
        lines = self._nonblank_lines()
        for index, line in enumerate(lines[:-1]):
            try:
                json.loads(line)
            except json.JSONDecodeError as exc:
                raise self._corruption(index + 1, exc) from exc

    def iter_events(self) -> Iterator[dict[str, Any]]:
        """Yield decoded events; middle JSON errors fail; skip malformed final line."""
        lines = self._nonblank_lines()
        if not lines:
            return iter(())

        last_index = len(lines) - 1

        def _gen() -> Iterator[dict[str, Any]]:
            for index, line in enumerate(lines):
                try:
                    yield json.loads(line)
                except json.JSONDecodeError as exc:
                    if index < last_index:
                        raise self._corruption(index + 1, exc) from exc

        return _gen()
