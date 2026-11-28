"""``opendj rec``: drive the running app's REC over HTTP (SETREC-11802).

The same routes as ``python -m apps.sets rec`` and the REC picker.

    opendj rec start --source master
    opendj rec status
    opendj rec stop
    opendj rec recover
    opendj rec list  (the daemon's sessions, newest first; HTTP twin of GET /api/sets)
    opendj rec remembered-input  (the last REC input choice, from the daemon)
    opendj rec quality [aac192|aac320|flac|wav]  (read, or set for the next recording, the recording quality)
    opendj rec auto-start [on|off]  (SETREC-15677: REC on the first deck play; no value reads it)
    opendj rec continue continue|stop  (SETREC-15677: answer "Continue recording from where you were?")
    opendj rec devices  (the capture inputs, from GET /api/sets/recorder/devices)
    opendj rec transitions SESSION_ID  (SET-12826; HTTP twin of GET /api/sets/{id}/transitions)
    opendj rec timeline SESSION_ID  (HTTP twin of GET /api/sets/{id}/timeline, one NDJSON event per line)
    opendj rec share get|publish SESSION_ID  (SET-08; HTTP twin of GET|POST /api/sets/{id}/share)
    opendj rec sessions  (the recorded set sessions, from GET /api/sets)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE, api_cli
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail
from apps.sets import rec_cli as sets_rec_cli
from apps.sets.recorder_service import RECORD_SOURCES

_USAGE_DISPATCH = (
    "usage: opendj rec start --source master|loopback|external|none [--device-name NAME] | status | stop | recover"
)
_USAGE_RECOVER = "usage: opendj rec recover"
_USAGE_TRANSITIONS = "usage: opendj rec transitions SESSION_ID"
_USAGE_TIMELINE = "usage: opendj rec timeline SESSION_ID"
_USAGE_REMEMBERED = "usage: opendj rec remembered-input"
_USAGE_LIST = "usage: opendj rec list"
_USAGE_QUALITY = "usage: opendj rec quality [QUALITY_ID]"
_USAGE_AUTO_START = "usage: opendj rec auto-start [on|off]"
_USAGE_CONTINUE = "usage: opendj rec continue continue|stop"
_USAGE_DEVICES = "usage: opendj rec devices"
_USAGE_SHARE = "usage: opendj rec share get|publish SESSION_ID"
_USAGE_SESSIONS = "usage: opendj rec sessions"


def _namespace(rest: Sequence[str], base_url: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="opendj rec")
    sub = parser.add_subparsers(dest="rec_cmd", required=True)
    for name in ("start", "status", "stop"):
        cmd = sub.add_parser(name)
        if name == "start":
            cmd.add_argument("--source", required=True, choices=RECORD_SOURCES)
            cmd.add_argument("--device-name", default=None)
            cmd.add_argument(
                "--sources",
                nargs="*",
                default=["djay_monitor", "opendj_decks"],
            )
    parsed, unknown = parser.parse_known_args(rest)
    if unknown:
        raise ValueError(f"unrecognized arguments: {' '.join(unknown)}")
    return argparse.Namespace(
        base_url=base_url,
        rec_cmd=parsed.rec_cmd,
        source=getattr(parsed, "source", None),
        device_name=getattr(parsed, "device_name", None),
        sources=getattr(parsed, "sources", ["djay_monitor", "opendj_decks"]),
        session_id=None,
    )


def _run_recover(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Recover over HTTP with the same status preflight as ``python -m apps.sets rec``."""
    if list(rest) in (["--help"], ["-h"], ["recover", "--help"], ["recover", "-h"]):
        print(_USAGE_RECOVER)
        print(_USAGE_TRANSITIONS)
        print(_USAGE_TIMELINE)
        return EXIT_CONFIRMED
    if list(rest) != ["recover"]:
        return _fail(as_json, "usage", _USAGE_RECOVER, EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    try:
        status = sets_rec_cli.recover(target.base_url)
    except sets_rec_cli.RecCommandFailed as error:
        return _fail(as_json, "recorder_recovery_failed", str(error), EXIT_FAILED)
    print(json.dumps(status, indent=2, sort_keys=True))
    return EXIT_CONFIRMED


def _run_session_read(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Print a session's transitions JSON or timeline NDJSON from the running app; it does not re-read disk."""
    command = rest[0]
    usage = _USAGE_TRANSITIONS if command == "transitions" else _USAGE_TIMELINE
    if len(rest) != 2 or not rest[1]:
        return _fail(as_json, "usage", usage, EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    ns = argparse.Namespace(rec_cmd=command, base_url=target.base_url, session_id=rest[1])
    try:
        code = sets_rec_cli.dispatch(ns)
    except sets_rec_cli.RecCommandFailed as error:
        return _fail(as_json, "rec_failed", str(error), EXIT_FAILED)
    if code != 0:
        return EXIT_FAILED if not as_json else _fail(as_json, "rec_failed", f"rec {command} failed", EXIT_FAILED)
    return EXIT_CONFIRMED


def _run_remembered_input(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Print the daemon's remembered-input document, preserving errors and exit codes."""
    if list(rest) != ["remembered-input"]:
        return _fail(as_json, "usage", _USAGE_REMEMBERED, EXIT_FAILED)
    return api_cli.run(["GET", "/api/sets/recorder/remembered-input"], as_json=as_json, lock=lock)


def _run_list(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Print the running app's session summaries; never reads a local sets folder."""
    if list(rest) != ["list"]:
        return _fail(as_json, "usage", _USAGE_LIST, EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    try:
        rows = sets_rec_cli.fetch_sessions(target.base_url)
    except sets_rec_cli.RecCommandFailed as error:
        return _fail(as_json, "rec_failed", str(error), EXIT_FAILED)
    if as_json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return EXIT_CONFIRMED
    if not rows:
        print("no sessions recorded yet")
    for row in rows:
        ended = row.get("ended_at") or "-"
        print(f"{row.get('session_id')}\t{row.get('started_at')}\t{ended}\t{row.get('share_state')}")
    return EXIT_CONFIRMED


def _run_quality(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """GET or PUT the recording quality (HTTP twin of /api/sets/recorder/quality)."""
    if len(rest) == 1:
        return api_cli.run(["GET", "/api/sets/recorder/quality"], as_json=as_json, lock=lock)
    elif len(rest) == 2 and rest[1]:
        body = json.dumps({"quality": rest[1]})
        return api_cli.run(["PUT", "/api/sets/recorder/quality", "--json", body], as_json=as_json, lock=lock)
    return _fail(as_json, "usage", _USAGE_QUALITY, EXIT_FAILED)


def _run_auto_start(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Read or switch REC on the first deck play (SETREC-15677)."""
    if list(rest) == ["auto-start"]:
        return api_cli.run(["GET", "/api/sets/recorder/auto-start"], as_json=as_json, lock=lock)
    if len(rest) == 2 and rest[1] in ("on", "off"):
        body = json.dumps({"enabled": rest[1] == "on"})
        return api_cli.run(["PUT", "/api/sets/recorder/auto-start", "--json", body], as_json=as_json, lock=lock)
    return _fail(as_json, "usage", _USAGE_AUTO_START, EXIT_FAILED)


def _run_continue(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Answer the continue question left by a recording a restart closed (SETREC-15677)."""
    if len(rest) != 2 or rest[1] not in ("continue", "stop"):
        return _fail(as_json, "usage", _USAGE_CONTINUE, EXIT_FAILED)
    body = json.dumps({"answer": rest[1]})
    return api_cli.run(["POST", "/api/sets/recorder/continue", "--json", body], as_json=as_json, lock=lock)


def _run_sessions(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Print the daemon's recorded set sessions, preserving errors and exit codes."""
    if list(rest) != ["sessions"]:
        return _fail(as_json, "usage", _USAGE_SESSIONS, EXIT_FAILED)
    return api_cli.run(["GET", "/api/sets"], as_json=as_json, lock=lock)


def _run_devices(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Print the daemon's capture-input list; it never lists devices itself."""
    if list(rest) != ["devices"]:
        return _fail(as_json, "usage", _USAGE_DEVICES, EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    try:
        devices = sets_rec_cli.list_devices(target.base_url)
    except sets_rec_cli.RecCommandFailed as error:
        return _fail(as_json, "rec_failed", str(error), EXIT_FAILED)
    print(json.dumps(devices, indent=2, sort_keys=True))
    return EXIT_CONFIRMED


def _run_share(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Read or publish a session's metadata-only share through the daemon; the POST route alone writes the share."""
    if len(rest) != 3 or rest[1] not in ("get", "publish") or not rest[2]:
        return _fail(as_json, "usage", _USAGE_SHARE, EXIT_FAILED)
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    ns = argparse.Namespace(rec_cmd="share", share_cmd=rest[1], base_url=target.base_url, session_id=rest[2])
    if sets_rec_cli.dispatch(ns) != 0:
        return EXIT_FAILED
    return EXIT_CONFIRMED


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    if list(rest) in (["--help"], ["-h"]):
        print(_USAGE_DISPATCH)
        print(_USAGE_RECOVER)
        print(_USAGE_LIST)
        print(_USAGE_SESSIONS)
        return EXIT_CONFIRMED
    if not rest:
        return _fail(as_json, "usage", _USAGE_DISPATCH, EXIT_FAILED)
    if rest[0] == "recover":
        return _run_recover(rest, as_json=as_json, lock=lock)
    if rest[0] in ("transitions", "timeline"):
        return _run_session_read(rest, as_json=as_json, lock=lock)
    if rest[0] == "remembered-input":
        return _run_remembered_input(rest, as_json=as_json, lock=lock)
    if rest[0] == "list":
        return _run_list(rest, as_json=as_json, lock=lock)
    if rest[0] == "quality":
        return _run_quality(rest, as_json=as_json, lock=lock)
    if rest[0] == "auto-start":
        return _run_auto_start(rest, as_json=as_json, lock=lock)
    if rest[0] == "continue":
        return _run_continue(rest, as_json=as_json, lock=lock)
    if rest[0] == "sessions":
        return _run_sessions(rest, as_json=as_json, lock=lock)
    if rest[0] == "devices":
        return _run_devices(rest, as_json=as_json, lock=lock)
    if rest[0] == "share":
        return _run_share(rest, as_json=as_json, lock=lock)
    if rest[0] not in ("start", "status", "stop"):
        return _fail(as_json, "usage", _USAGE_DISPATCH, EXIT_FAILED)
    return _run_dispatch(rest, as_json=as_json, lock=lock)


def _run_dispatch(rest: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Parse start/status/stop before discovery, then delegate to ``apps.sets`` rec dispatch."""
    try:
        args = _namespace(rest, "")
    except (ValueError, argparse.ArgumentError) as error:
        return _fail(as_json, "usage", str(error), EXIT_FAILED)
    except SystemExit:
        return _fail(as_json, "usage", _USAGE_DISPATCH, EXIT_FAILED)
    try:
        args.base_url = resolve_backend_base_url(lock_path=lock).base_url
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    try:
        code = sets_rec_cli.dispatch(args)
    except sets_rec_cli.RecCommandFailed as error:
        return _fail(as_json, "rec_failed", str(error), EXIT_FAILED)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
