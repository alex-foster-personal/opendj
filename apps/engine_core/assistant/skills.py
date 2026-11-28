"""OJ's skills: short procedures OJ follows the same way every time, kept as plain files.

A skill is a folder holding ``SKILL.md``: front matter ``name`` and ``description`` (one
"Use when ..." line), then a short Markdown body of steps. A body links another skill as
``[[other-skill]]`` instead of restating its steps; those links are the hierarchy (uses,
used by). Extra ``.md`` files in the folder are read only when the body points at them.

Where they live:

- user skills: ``<library data dir>/oj-skills/<name>/SKILL.md`` (beside ``oj-memory.json``);
- built-in skills: shipped read-only in ``skills_builtin/`` inside this package. Saving one
  writes a user copy of the same name that wins; deleting that copy resets to the built-in.

Every save keeps a version (the last :data:`HISTORY_KEEP` per file, in ``.history`` inside
the skill folder) and delete moves the folder to ``oj-skills/.trash/``, so both undo. That
is why OJ's saves need no approval prompt.

OJ's prompt carries only the index (one ``name: description`` line per skill, at most
:data:`INDEX_CAP` chars); bodies load on demand. One lint function serves the editor and
OJ's own saves.

Mimicked: the Agent Skills format (front matter name and description, a "use when"
description, progressive disclosure) as Claude Code uses it. ADR:
private-path-redacted.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any

from apps.engine_core.assistant.skills_format import (  # re-exported
    _LINK_RE,
    AUTHORS,
    BUILTIN_DIR,
    EXTRA_FILE_MAX_CHARS,
    HISTORY_DIRNAME,
    HISTORY_KEEP,
    INDEX_CAP,
    INDEX_HEADER,
    OJ_MAX_CHARS,
    OJ_MAX_LINES,
    SKILL_FILENAME,
    SKILLS_DIRNAME,
    TRASH_DIRNAME,
    USAGE_FILENAME,
    SkillConflict,
    SkillError,
    _check_extra_path,
    _check_name,
    _issue,
    _read_json,
    _stamp,
    _version_path,
    _write_bytes,
    _write_json,
    compose,
    fit_index,
    links,
    lint_draft,
    parse,
)

_LOCK = threading.RLock()


# ----- the store -------------------------------------------------------------
class SkillStore:
    """User skills in ``<data_dir>/oj-skills`` over the read-only built-ins."""

    def __init__(
        self,
        data_dir: Path | str,
        *,
        builtin_dir: Path = BUILTIN_DIR,
        known_tools: frozenset[str] | None = None,
    ) -> None:
        self.root = Path(data_dir) / SKILLS_DIRNAME
        self.builtin_dir = builtin_dir
        self.known_tools = known_tools

    # ----- reading ---------------------------------------------------------
    def _user_dir(self, name: str) -> Path:
        return self.root / name

    def _names(self, base: Path) -> set[str]:
        if not base.is_dir():
            return set()
        return {p.name for p in base.iterdir() if not p.name.startswith(".") and (p / SKILL_FILENAME).is_file()}

    def _source(self, name: str) -> str | None:
        user = (self._user_dir(name) / SKILL_FILENAME).is_file()
        builtin = (self.builtin_dir / name / SKILL_FILENAME).is_file()
        if user and builtin:
            return "user_override"
        if user:
            return "user"
        if builtin:
            return "builtin"
        return None

    def _folder(self, name: str) -> Path:
        source = self._source(name)
        if source is None:
            raise SkillError("not_found", f"no skill {name!r}")
        return self.builtin_dir / name if source == "builtin" else self._user_dir(name)

    def _raw(self, name: str) -> str:
        return (self._folder(name) / SKILL_FILENAME).read_bytes().decode("utf-8")

    def _parts(self, name: str) -> tuple[str, str] | None:
        parsed = parse(self._raw(name))
        if parsed is None:
            return None
        return parsed[0].get("description", ""), parsed[1]

    def _bodies(self) -> dict[str, str]:
        bodies: dict[str, str] = {}
        for name in self._all_names():
            parts = self._parts(name)
            bodies[name] = "" if parts is None else parts[1]
        return bodies

    def _all_names(self) -> list[str]:
        return sorted(self._names(self.root) | self._names(self.builtin_dir))

    def _log(self, name: str) -> list[dict[str, Any]]:
        return _read_json(self._user_dir(name) / HISTORY_DIRNAME / "log.json", [])

    def _updated_at(self, name: str) -> str | None:
        if self._source(name) == "builtin":
            return None
        entries = [e for e in self._log(name) if e["file"] == SKILL_FILENAME]
        if entries:
            return str(entries[-1]["saved_at"])
        return _stamp((self._user_dir(name) / SKILL_FILENAME).stat().st_mtime)

    def _usage(self) -> dict[str, dict[str, Any]]:
        return _read_json(self.root / USAGE_FILENAME, {})

    def _row(self, name: str, bodies: dict[str, str], trimmed: set[str], usage: dict[str, Any]) -> dict[str, Any]:
        parts = self._parts(name)
        if parts is None:
            description, body = "", ""
            lint = [
                _issue("error", "front_matter_damaged", f"{SKILL_FILENAME} has no front matter; save it again to fix")
            ]
        else:
            description, body = parts
            lint = self._lint(name, description, body, bodies)
        if name in trimmed:
            lint.append(
                _issue("info", "index_name_only", "the prompt index is full, so OJ sees this skill's name only")
            )
        folder = self._folder(name)
        files = sorted(
            p.name for p in folder.iterdir() if p.is_file() and p.suffix == ".md" and not p.name.startswith(".")
        )
        used = usage.get(name, {})
        return {
            "name": name,
            "description": description,
            "source": self._source(name),
            "files": [SKILL_FILENAME] + [f for f in files if f != SKILL_FILENAME],
            "uses": links(body),
            "used_by": sorted(other for other, text in bodies.items() if other != name and name in links(text)),
            "lint": lint,
            "updated_at": self._updated_at(name),
            "last_used_at": used.get("last_used_at"),
            "use_count": int(used.get("use_count", 0)),
        }

    def list_all(self) -> list[dict[str, Any]]:
        with _LOCK:
            bodies, usage = self._bodies(), self._usage()
            _, trimmed = self._index(usage)
            return [self._row(name, bodies, trimmed, usage) for name in self._all_names()]

    def get(self, name: str) -> dict[str, Any]:
        with _LOCK:
            usage = self._usage()
            _, trimmed = self._index(usage)
            row = self._row(name, self._bodies(), trimmed, usage)
            raw = self._raw(name)
            parsed = parse(raw)
            return {**row, "body": "" if parsed is None else parsed[1], "raw": raw}

    def read_for_use(self, name: str) -> dict[str, Any]:
        """What OJ's ``skill_read`` gets: the skill, with one more use counted."""
        with _LOCK:
            self._folder(name)
            usage = self._usage()
            used = usage.setdefault(name, {"use_count": 0})
            used["use_count"] = int(used.get("use_count", 0)) + 1
            used["last_used_at"] = _stamp(time.time())
            _write_json(self.root / USAGE_FILENAME, usage)
            return self.get(name)

    def read_file(self, name: str, path: str) -> str:
        _check_extra_path(path)
        target = self._folder(name) / path
        if not target.is_file():
            raise SkillError("not_found", f"skill {name!r} has no file {path!r}")
        return target.read_bytes().decode("utf-8")

    # ----- lint and index ----------------------------------------------------
    def _lint(self, name: str, description: str, body: str, bodies: dict[str, str]) -> list[dict[str, str]]:
        return lint_draft(name, description, body, bodies, self.known_tools)

    def lint(self, name: str, *, description: str, body: str) -> list[dict[str, str]]:
        """Problems with a draft, as the editor shows them while typing."""
        with _LOCK:
            return self._lint(name, description, body, self._bodies())

    def _index(self, usage: dict[str, Any]) -> tuple[str, set[str]]:
        names = self._all_names()
        names.sort(key=lambda n: usage.get(n, {}).get("last_used_at") or "", reverse=True)
        entries: list[tuple[str, str]] = []
        for name in names:
            parts = self._parts(name)
            entries.append((name, " ".join(parts[0].split()) if parts else ""))
        return fit_index(entries)

    def index(self) -> tuple[str, set[str]]:
        """OJ's prompt index (most recently used first) and the skills it shows by name only or drops."""
        with _LOCK:
            return self._index(self._usage())

    # ----- writing -----------------------------------------------------------
    def _record(self, name: str, file: str, text: str, by: str) -> str:
        history = self._user_dir(name) / HISTORY_DIRNAME
        log = self._log(name)
        version = max((int(e["version"]) for e in log if e["file"] == file), default=0) + 1
        now = time.time()
        stamp = _stamp(now)
        last = max((str(e["saved_at"]) for e in log), default="")
        while stamp <= last:
            now += 1e-6
            stamp = _stamp(now)
        _write_bytes(_version_path(history, file, version), text.encode("utf-8"))
        log.append({"version": version, "file": file, "saved_at": stamp, "by": by, "chars": len(text)})
        same_file = [e for e in log if e["file"] == file]
        for old in same_file[:-HISTORY_KEEP]:
            _version_path(history, file, int(old["version"])).unlink(missing_ok=True)
            log.remove(old)
        _write_json(history / "log.json", log)
        return stamp

    def _ensure_user_copy(self, name: str) -> None:
        """Saving a built-in starts a user copy with the built-in's extra files."""
        if self._source(name) == "builtin":
            for extra in (self.builtin_dir / name).iterdir():
                if extra.is_file() and extra.name != SKILL_FILENAME and extra.suffix == ".md":
                    _write_bytes(self._user_dir(name) / extra.name, extra.read_bytes())

    def _write_skill(self, name: str, description: str, body: str, by: str) -> None:
        raw = compose(name, description, body)
        self._ensure_user_copy(name)
        _write_bytes(self._user_dir(name) / SKILL_FILENAME, raw.encode("utf-8"))
        self._record(name, SKILL_FILENAME, raw, by)

    def save(
        self,
        name: str,
        *,
        description: str,
        body: str,
        expected_updated_at: str | None = None,
        by: str = "user",
    ) -> dict[str, Any]:
        """Create or update; a person may save past the length warnings, OJ may not."""
        if by not in AUTHORS:
            raise SkillError("invalid_arguments", f"by must be one of {AUTHORS}")
        _check_name(name)
        with _LOCK:
            if expected_updated_at is not None and self._source(name) is not None:
                current = self.get(name)
                if current["updated_at"] != expected_updated_at:
                    raise SkillConflict(current)
            found = self._lint(name, description, body, self._bodies())
            errors = [i for i in found if i["level"] == "error"]
            if errors:
                raise SkillError("lint_refused", errors[0]["message"], found)
            if by == "oj" and (len(body.splitlines()) > OJ_MAX_LINES or len(body) > OJ_MAX_CHARS):
                limits = f"OJ keeps a skill to {OJ_MAX_LINES} lines and {OJ_MAX_CHARS} chars"
                raise SkillError("lint_refused", f"{limits}; split it and link the parts", found)
            self._write_skill(name, description, body, by)
            return self.get(name)

    def write_file(self, name: str, path: str, text: str, *, by: str = "user") -> dict[str, Any]:
        _check_extra_path(path)
        if len(text) > EXTRA_FILE_MAX_CHARS:
            raise SkillError("invalid_arguments", f"an extra file is {EXTRA_FILE_MAX_CHARS} chars or fewer")
        with _LOCK:
            self._folder(name)
            if self._source(name) == "builtin":
                self._ensure_user_copy(name)
                _write_bytes(
                    self._user_dir(name) / SKILL_FILENAME, (self.builtin_dir / name / SKILL_FILENAME).read_bytes()
                )
            _write_bytes(self._user_dir(name) / path, text.encode("utf-8"))
            self._record(name, path, text, by)
            return self.get(name)

    def delete_file(self, name: str, path: str) -> dict[str, Any]:
        _check_extra_path(path)
        with _LOCK:
            if self._source(name) == "builtin":
                raise SkillError("builtin_readonly", f"{name} is built in; save it first to make your own copy")
            target = self._user_dir(name) / path
            if not target.is_file():
                raise SkillError("not_found", f"skill {name!r} has no file {path!r}")
            target.unlink()
            return self.get(name)

    def _trash_copies(self, name: str) -> list[Path]:
        trash = self.root / TRASH_DIRNAME
        if not trash.is_dir():
            return []
        return sorted(p for p in trash.iterdir() if p.name.rsplit("--", 1)[0] == name)

    def delete(self, name: str) -> dict[str, Any]:
        """Move the user folder to trash; for an override this resets to the built-in."""
        with _LOCK:
            source = self._source(name)
            if source is None:
                raise SkillError("not_found", f"no skill {name!r}")
            if source == "builtin":
                raise SkillError("builtin_readonly", f"{name} is built in and cannot be deleted")
            trash = self.root / TRASH_DIRNAME
            trash.mkdir(parents=True, exist_ok=True)
            target = trash / f"{name}--{_stamp(time.time())}"
            shutil.move(str(self._user_dir(name)), str(target))
            return {"deleted": name, "trashed_as": target.name, "source_after": self._source(name)}

    def history(self, name: str, *, file: str = SKILL_FILENAME) -> list[dict[str, Any]]:
        """Saved versions of one file, newest first; a deleted skill's history is read from its trashed copy."""
        with _LOCK:
            log = self._log(name)
            if not log and not self._user_dir(name).exists():
                copies = self._trash_copies(name)
                if copies:
                    log = _read_json(copies[-1] / HISTORY_DIRNAME / "log.json", [])
            return [e for e in reversed(log) if e["file"] == file]

    def restore(
        self, name: str, *, version: int | None = None, file: str = SKILL_FILENAME, by: str = "user"
    ) -> dict[str, Any]:
        """Undo: bring a deleted skill back from trash, then (if given) save an earlier version again."""
        with _LOCK:
            if not self._user_dir(name).exists():
                copies = self._trash_copies(name)
                if copies:
                    shutil.move(str(copies[-1]), str(self._user_dir(name)))
                elif version is None:
                    raise SkillError("not_found", f"no deleted copy of {name!r} to restore")
            if version is None:
                return self.get(name)
            entry = next((e for e in self._log(name) if e["file"] == file and int(e["version"]) == version), None)
            if entry is None:
                raise SkillError("not_found", f"skill {name!r} has no version {version} of {file}")
            text = _version_path(self._user_dir(name) / HISTORY_DIRNAME, file, version).read_bytes().decode("utf-8")
            if file != SKILL_FILENAME:
                return self.write_file(name, file, text, by=by)
            parsed = parse(text)
            if parsed is None:
                raise SkillError("store_damaged", f"version {version} of {name!r} has no front matter")
            self._write_skill(name, parsed[0].get("description", ""), parsed[1], by)
            return self.get(name)

    def rename(self, name: str, *, to: str) -> dict[str, Any]:
        """Rename a user skill and rewrite ``[[name]]`` links in the other user skills."""
        _check_name(to)
        with _LOCK:
            source = self._source(name)
            if source is None:
                raise SkillError("not_found", f"no skill {name!r}")
            if source != "user":
                raise SkillError("builtin_readonly", f"{name} is built in (or a copy of one) and keeps its name")
            if self._source(to) is not None or self._user_dir(to).exists():
                raise SkillError("name_taken", f"a skill named {to!r} already exists")
            shutil.move(str(self._user_dir(name)), str(self._user_dir(to)))
            parsed = parse(self._raw(to))
            if parsed is not None:
                _write_bytes(
                    self._user_dir(to) / SKILL_FILENAME,
                    compose(to, parsed[0].get("description", ""), parsed[1]).encode("utf-8"),
                )
            rewritten: list[str] = []
            for other in sorted(self._names(self.root)):
                parts = self._parts(other)
                if other == to or parts is None or name not in links(parts[1]):
                    continue
                body = _LINK_RE.sub(lambda m: f"[[{to}]]" if m.group(1).strip() == name else m.group(0), parts[1])
                self._write_skill(other, parts[0], body, "user")
                rewritten.append(other)
            usage = self._usage()
            if name in usage:
                usage[to] = usage.pop(name)
                _write_json(self.root / USAGE_FILENAME, usage)
            return {"skill": self.get(to), "rewritten": rewritten}


def index_prompt(store: SkillStore) -> str:
    """OJ's prompt section listing every skill (header included, :data:`INDEX_CAP` chars at most)."""
    text, _ = store.index()
    return f"{INDEX_HEADER}\n{text}" if text else ""


__all__ = [
    "INDEX_CAP",
    "SKILLS_DIRNAME",
    "SkillConflict",
    "SkillError",
    "SkillStore",
    "compose",
    "index_prompt",
    "links",
    "parse",
]
