"""The skill file format, its lint rules and the prompt index fit, with no file access.

Store and context: :mod:`apps.engine_core.assistant.skills`.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Literal

# ----- configuration ------------------------------------------------------
SKILLS_DIRNAME: str = "oj-skills"
SKILL_FILENAME: str = "SKILL.md"
HISTORY_DIRNAME: str = ".history"
TRASH_DIRNAME: str = ".trash"
USAGE_FILENAME: str = ".usage.json"
BUILTIN_DIR: Path = Path(__file__).with_name("skills_builtin")

HISTORY_KEEP: int = 20
INDEX_CAP: int = 1500
#: The most recently used skills keep their descriptions even when names alone would fill the index.
INDEX_FULL_MIN: int = 3
NAME_MAX: int = 40
DESCRIPTION_MAX: int = 160
CLEAN_LINES: int = 30
CLEAN_CHARS: int = 1200
OJ_MAX_LINES: int = 60
OJ_MAX_CHARS: int = 2400
RESTATED_LINES: int = 3
EXTRA_FILE_MAX_CHARS: int = 20000

Author = Literal["user", "oj"]
AUTHORS: tuple[str, ...] = ("user", "oj")

_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_EXTRA_FILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.md$")
_LINK_RE = re.compile(r"\[\[([^\[\]\n]+)\]\]")
_TOOL_RE = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")
_STAMP_FORMAT = "%Y-%m-%dT%H:%M:%S"


class SkillError(ValueError):
    def __init__(self, code: str, message: str, lint: list[dict[str, str]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.lint = lint or []


class SkillConflict(SkillError):
    """A save named an ``expected_updated_at`` that is no longer current."""

    def __init__(self, current: dict[str, Any]) -> None:
        super().__init__("stale_write", f"skill {current['name']} changed since {current['updated_at']}")
        self.current = current


# ----- small helpers -------------------------------------------------------
def _stamp(seconds: float) -> str:
    whole = int(seconds)
    return f"{time.strftime(_STAMP_FORMAT, time.gmtime(whole))}.{int((seconds - whole) * 1e6):06d}Z"


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def _read_json(path: Path, empty: Any) -> Any:
    if not path.exists():
        return empty
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, type(empty)):
        raise SkillError("store_damaged", f"{path.name} is damaged; refusing to overwrite it")
    return value


def _write_json(path: Path, value: Any) -> None:
    _write_bytes(path, (json.dumps(value, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))


def compose(name: str, description: str, body: str) -> str:
    """The exact file text: front matter from the fields, then the body byte for byte."""
    return f"---\nname: {name}\ndescription: {description}\n---\n{body}"


def parse(raw: str) -> tuple[dict[str, str], str] | None:
    """``(front matter, body)``, or None when the front matter is missing or unclosed."""
    if not raw.startswith("---\n"):
        return None
    end = raw.find("\n---\n", 3)
    if end < 0:
        return None
    meta: dict[str, str] = {}
    for line in raw[4:end].split("\n"):
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    return meta, raw[end + 5 :]


def links(body: str) -> list[str]:
    """Skill names a body links, in first-seen order."""
    return list(dict.fromkeys(match.strip() for match in _LINK_RE.findall(body)))


def _issue(level: str, code: str, message: str) -> dict[str, str]:
    return {"level": level, "code": code, "message": message}


def _check_name(name: str) -> None:
    if not _NAME_RE.match(name) or len(name) > NAME_MAX:
        raise SkillError("invalid_name", f"name must be kebab-case, {NAME_MAX} chars or fewer: {name!r}")


def _version_path(history: Path, file: str, version: int) -> Path:
    return history / Path(file).stem / f"{version}.md"


def _check_extra_path(path: str) -> None:
    if not _EXTRA_FILE_RE.match(path) or path == SKILL_FILENAME:
        raise SkillError(
            "invalid_path", f"an extra file is one lowercase name ending .md beside SKILL.md, not {path!r}"
        )


# ----- lint rules -------------------------------------------------------------
def _lint_name(name: str) -> list[dict[str, str]]:
    if _NAME_RE.match(name) and len(name) <= NAME_MAX:
        return []
    return [_issue("error", "invalid_name", f"name must be kebab-case, {NAME_MAX} chars or fewer")]


def _lint_description(description: str) -> list[dict[str, str]]:
    if not description.strip():
        return [_issue("error", "description_missing", "a description is required")]
    if "\n" in description or "\r" in description:
        return [_issue("error", "description_multiline", "the description is one line")]
    found = []
    if not description.startswith("Use when"):
        found.append(_issue("warning", "description_use_when", 'the description starts with "Use when"'))
    if len(description) > DESCRIPTION_MAX:
        found.append(_issue("warning", "description_too_long", f"the description is {DESCRIPTION_MAX} chars or fewer"))
    return found


def _lint_length(body: str) -> list[dict[str, str]]:
    lines = len(body.splitlines())
    if lines <= CLEAN_LINES and len(body) <= CLEAN_CHARS:
        return []
    limits = f"keep to {CLEAN_LINES} lines and {CLEAN_CHARS} chars"
    return [_issue("warning", "body_long", f"{lines} lines, {len(body)} chars; {limits}")]


def _lint_links(name: str, body: str, bodies: dict[str, str]) -> list[dict[str, str]]:
    found = []
    own = [line.strip() for line in body.splitlines() if line.strip()]
    for linked in links(body):
        if linked not in bodies:
            found.append(_issue("warning", "unknown_link", f"[[{linked}]] is not a skill"))
            continue
        theirs = {line.strip() for line in bodies[linked].splitlines() if line.strip()}
        if linked != name and sum(1 for line in own if line in theirs) >= RESTATED_LINES:
            message = f"{RESTATED_LINES} or more lines repeat [[{linked}]]; link it instead"
            found.append(_issue("warning", "restates_linked_skill", message))
    return found


def lint_draft(
    name: str, description: str, body: str, bodies: dict[str, str], known_tools: frozenset[str] | None
) -> list[dict[str, str]]:
    """Every problem with a skill draft; ``bodies`` are the other skills' bodies by name."""
    found = _lint_name(name) + _lint_description(description) + _lint_length(body)
    found += _lint_links(name, body, bodies)
    if known_tools is not None:
        found += [
            _issue("warning", "unknown_tool", f"`{tool}` is not one of OJ's tools")
            for tool in dict.fromkeys(_TOOL_RE.findall(body))
            if tool not in known_tools
        ]
    return found


# ----- the prompt index ---------------------------------------------------------
#: Heads the index in OJ's prompt; counted inside :data:`INDEX_CAP`.
INDEX_HEADER: str = "Your skills (name: when to follow it). Before a job one fits, skill_read it, follow it, say which:"


def _render_index(entries: list[tuple[str, str]], count_full: int, kept: int) -> str:
    lines = [f"{n}: {d}" if i < count_full and d else n for i, (n, d) in enumerate(entries[:kept])]
    if kept < len(entries):
        lines.append(f"(+{len(entries) - kept} more, read by name)")
    return "\n".join(lines)


def _most_that_fit(entries: list[tuple[str, str]], count_full: int, cap: int) -> int | None:
    """The most entries that fit when the first ``count_full`` keep their descriptions."""
    for kept in range(len(entries), count_full - 1, -1):
        if len(_render_index(entries, count_full, kept)) <= cap:
            return kept
    return None


def fit_index(entries: list[tuple[str, str]], cap: int = INDEX_CAP - len(INDEX_HEADER) - 1) -> tuple[str, set[str]]:
    """The index text for ``(name, description)`` entries, most recently used first, and the
    names it shows without a description or drops. The first :data:`INDEX_FULL_MIN` keep
    their descriptions even when names alone would fill the cap."""
    full = min(INDEX_FULL_MIN, len(entries))
    while full > 0 and _most_that_fit(entries, full, cap) is None:
        full -= 1
    kept = _most_that_fit(entries, full, cap) or 0
    while full < kept and len(_render_index(entries, full + 1, kept)) <= cap:
        full += 1
    return _render_index(entries, full, kept), {n for i, (n, _) in enumerate(entries) if i >= full}
