"""CRASH-16130: the local crash list, ``<data>/logs/crashes.jsonl``.

The Electron shell appends a line for its own crashes (main exception,
renderer or child process gone, window unresponsive, engine exit or hang,
``apps/desktop/electron/src/crash-log.ts``); the engine appends its own
unhandled exceptions here through :func:`install_engine_crash_hooks`. Agents
read the list through ``GET /api/v1/crashes`` and ``opendj crashes``; the app
offers the unseen ones on next launch. Nothing here leaves the machine.

-Claude
"""

from __future__ import annotations

import faulthandler
import json
import os
import secrets
import sys
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any

CRASH_LOG_NAME = Path("logs") / "crashes.jsonl"
CRASH_SEEN_NAME = Path("logs") / "crashes.seen.json"
ENGINE_LOG_NAME = Path("logs") / "engine.log"
FAULTHANDLER_LOG_NAME = Path("logs") / "engine-faulthandler.log"
CRASH_LOG_TAIL_LINES = 40
CRASH_SCHEMA = 1


@dataclass(frozen=True)
class CrashPaths:
    data_dir: Path

    @property
    def crashes(self) -> Path:
        return self.data_dir / CRASH_LOG_NAME

    @property
    def seen(self) -> Path:
        return self.data_dir / CRASH_SEEN_NAME

    @property
    def engine_log(self) -> Path:
        return self.data_dir / ENGINE_LOG_NAME


# ----- writing ---------------------------------------------------------------


def _log_tail(path: Path, lines: int) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()[-lines:]


def read_app_mode(data_dir: Path) -> str | None:
    """The mode in ``state/ui-prefs.json`` (the same file the shell reads)."""
    try:
        prefs = json.loads((data_dir / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    mode = prefs.get("app_mode") if isinstance(prefs, dict) else None
    value = mode.get("id") if isinstance(mode, dict) else None
    return value if isinstance(value, str) else None


def build_crash_record(
    paths: CrashPaths,
    *,
    kind: str,
    reason: str,
    detail: str,
    build: dict[str, Any] | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    at = (now or datetime.now(UTC)).astimezone(UTC)
    return {
        "schema": CRASH_SCHEMA,
        "id": secrets.token_hex(8),
        "at": at.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "source": "engine",
        "kind": kind,
        "reason": reason,
        "detail": detail,
        "build": build,
        "mode": read_app_mode(paths.data_dir),
        "log_tail": _log_tail(paths.engine_log, CRASH_LOG_TAIL_LINES),
    }


def append_crash(paths: CrashPaths, record: dict[str, Any]) -> None:
    paths.crashes.parent.mkdir(parents=True, exist_ok=True)
    with paths.crashes.open("a", encoding="utf-8") as out:
        out.write(json.dumps(record, sort_keys=True) + "\n")


def install_engine_crash_hooks(data_dir: Path, read_build: Callable[[], dict[str, Any] | None]) -> None:
    """Record the engine's unhandled exceptions (main and worker threads) and
    native faults. The previous hooks still run after the record is written."""
    paths = CrashPaths(data_dir)
    previous_excepthook = sys.excepthook
    previous_threading_hook = threading.excepthook

    def _record(kind: str, exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        try:
            try:
                build = read_build()
            except Exception as error:  # the build read must not lose the crash
                build = {"error": f"build info unavailable: {error}"}
            detail = "".join(traceback.format_exception(exc_type, exc, tb))
            append_crash(
                paths,
                build_crash_record(paths, kind=kind, reason=f"{exc_type.__name__}: {exc}", detail=detail, build=build),
            )
        except Exception as error:
            sys.stderr.write(f"[crash-log write failed] {error}\n")

    def _excepthook(exc_type: type[BaseException], exc: BaseException, tb: TracebackType | None) -> None:
        if not issubclass(exc_type, KeyboardInterrupt):
            _record("engine-exception", exc_type, exc, tb)
        previous_excepthook(exc_type, exc, tb)

    def _threading_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None and not issubclass(args.exc_type, SystemExit):
            _record("engine-thread-exception", args.exc_type, args.exc_value, args.exc_traceback)
        previous_threading_hook(args)

    sys.excepthook = _excepthook
    threading.excepthook = _threading_hook
    fault_path = data_dir / FAULTHANDLER_LOG_NAME
    fault_path.parent.mkdir(parents=True, exist_ok=True)
    # Kept open for the life of the process: faulthandler writes to it from a signal handler.
    faulthandler.enable(file=open(fault_path, "a", encoding="utf-8"), all_threads=True)  # noqa: SIM115


# ----- engine deaths into the error sink -------------------------------------

#: Shell records of an engine that died or was killed for not answering (``supervisor.ts``).
ENGINE_DEATH_KINDS = frozenset({"engine-exit", "engine-hang"})
#: Which deaths and how much of the faulthandler log the error sink already holds.
CRASH_SUNK_NAME = Path("logs") / "crashes.sunk.json"
#: Frames of the faulting thread kept in a sink event, most recent first.
DEATH_FRAMES = 8
#: A first run (no marker yet) sinks at most this many of the newest deaths, so an old list is not replayed.
DEATH_BACKLOG = 20


@dataclass(frozen=True)
class FaultTrace:
    """One ``Fatal Python error`` block faulthandler wrote: its first line and the faulting thread's frames."""

    fatal: str
    frames: tuple[str, ...]


def _short_frame(line: str) -> str:
    """``File "/a/b/soundfile.py", line 1216 in _open`` as ``soundfile.py:1216 _open``."""
    head, _, func = line.strip().partition(" in ")
    quoted, _, where = head.partition('", line ')
    name = Path(quoted.removeprefix('File "')).name
    return f"{name}:{where} {func}".strip()


def fault_traces(text: str) -> list[FaultTrace]:
    """Every fatal block in ``text``, oldest first; the frames are the current (faulting) thread's."""
    traces = []
    for block in text.split("Fatal Python error: ")[1:]:
        lines = block.splitlines()
        start = next((i for i, line in enumerate(lines) if line.startswith("Current thread")), None)
        if start is None:
            start = next((i for i, line in enumerate(lines) if line.startswith("Thread ")), None)
        frames: list[str] = []
        for line in lines[start + 1 :] if start is not None else []:
            if not line.startswith("  File "):
                break
            frames.append(_short_frame(line))
        traces.append(FaultTrace(fatal=lines[0].strip() if lines else "", frames=tuple(frames[:DEATH_FRAMES])))
    return traces


def _read_sunk(paths: CrashPaths) -> tuple[set[str], int, bool]:
    try:
        value = json.loads((paths.data_dir / CRASH_SUNK_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set(), 0, False
    if not isinstance(value, dict) or not isinstance(value.get("ids"), list):
        raise TypeError(f"{paths.data_dir / CRASH_SUNK_NAME} must hold {{ids: [...], fault_offset: int}}")
    return {str(v) for v in value["ids"]}, int(value.get("fault_offset", 0)), True


def _shell_deaths(paths: CrashPaths) -> list[dict[str, Any]]:
    try:
        text = paths.crashes.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    deaths = []
    for line in text.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue  # read_crashes reports malformed lines; a death record is never one of them
        if isinstance(record, dict) and record.get("source") == "shell" and record.get("kind") in ENGINE_DEATH_KINDS:
            deaths.append(record)
    return deaths


def _death_message(record: dict[str, Any], trace: FaultTrace | None) -> str:
    how = str(record.get("detail") or record.get("reason") or "unknown")
    if trace is None:
        return f"engine died ({record['kind']}): {how}; no fault trace"
    top = "; ".join(trace.frames) or "no Python frames"
    return f"engine died ({record['kind']}): {how}; {trace.fatal}; faulting thread: {top}"


def sink_engine_deaths(data_dir: Path) -> int:
    """Copy each engine death the shell recorded into the error sink, once; returns how many were sunk.

    Run by the engine that starts after one died: the dead one could not write. Fault blocks its faulthandler
    appended since the last run belong to the newest death that exited (a hang is killed, so it has none).
    """
    from apps.shared.telemetry.sink import capture_error_event

    paths = CrashPaths(data_dir)
    sunk, fault_offset, has_marker = _read_sunk(paths)
    deaths = _shell_deaths(paths)
    pending = [r for r in deaths if str(r.get("id")) not in sunk]
    if not has_marker:
        pending = pending[-DEATH_BACKLOG:]
    fault_path = data_dir / FAULTHANDLER_LOG_NAME
    try:
        with fault_path.open("rb") as fault_log:
            fault_log.seek(fault_offset)
            fault_text = fault_log.read().decode("utf-8", errors="replace")
            fault_end = fault_log.tell()
    except FileNotFoundError:
        fault_text, fault_end = "", 0
    traces = fault_traces(fault_text)
    exits = [r for r in pending if r.get("kind") == "engine-exit"]
    newest_exit = exits[-1]["id"] if exits else None
    for record in pending:
        trace = traces[-1] if traces and record.get("id") == newest_exit else None
        capture_error_event(
            message=_death_message(record, trace),
            source_site=f"engine-death:{record['kind']}",
            kind="engine",
            local_message=f"{_death_message(record, trace)} (crash {record.get('id')} at {record.get('at')})",
        )
    marker = {"ids": sorted(sunk | {str(r.get("id")) for r in deaths}), "fault_offset": fault_end}
    (data_dir / CRASH_SUNK_NAME).parent.mkdir(parents=True, exist_ok=True)
    (data_dir / CRASH_SUNK_NAME).write_text(json.dumps(marker), encoding="utf-8")
    return len(pending)


# ----- reading ---------------------------------------------------------------


def _read_seen(paths: CrashPaths) -> set[str]:
    try:
        value = json.loads(paths.seen.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    if not isinstance(value, list):
        raise ValueError(f"{paths.seen} must hold a JSON list of crash ids")
    return {str(v) for v in value}


def read_crashes(paths: CrashPaths, *, unseen_only: bool, limit: int) -> dict[str, Any]:
    """Newest first. A malformed line is reported, never dropped silently."""
    seen = _read_seen(paths)
    records: list[dict[str, Any]] = []
    malformed = 0
    try:
        lines = paths.crashes.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            malformed += 1
            continue
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            malformed += 1
            continue
        record["seen"] = record["id"] in seen
        records.append(record)
    unseen = [r for r in records if not r["seen"]]
    chosen = unseen if unseen_only else records
    chosen.sort(key=lambda r: str(r.get("at", "")), reverse=True)
    return {
        "path": str(paths.crashes),
        "total": len(records),
        "unseen_count": len(unseen),
        "malformed_lines": malformed,
        "crashes": chosen[:limit],
    }


def mark_seen(paths: CrashPaths, ids: list[str]) -> int:
    """Add ``ids`` to the seen list; returns how many were new."""
    seen = _read_seen(paths)
    before = len(seen)
    seen.update(ids)
    paths.seen.parent.mkdir(parents=True, exist_ok=True)
    tmp = paths.seen.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(seen)), encoding="utf-8")
    os.replace(tmp, paths.seen)
    return len(seen) - before
