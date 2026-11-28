"""``opendj oj``: the OJ panel settings an agent can read and set (OJ approval modes).

    opendj oj approvals                     which kinds of OJ action run without asking
    opendj oj approvals set playback decks  pre-approve those groups (replaces the set)
    opendj oj approvals set none            ask for everything again
    opendj oj feedback [--since ISO] [--state S]  what he asked OJ for, and how far each got
    opendj oj feedback set <id> <state> [note]    move an entry: filed, built, in_app, declined
    opendj oj memory                        OJ's memory notes on this computer
    opendj oj memory add <text>             add a note
    opendj oj memory forget <id>            forget a note
    opendj oj skills                        OJ's skills, with links and lint, and how full the prompt index is
    opendj oj skills show <name>            one skill with its body
    opendj oj skills save <name> <description> <body-file|->   create or update (- reads stdin)
    opendj oj skills delete <name>          to trash (for a copy of a built-in: reset to the built-in)
    opendj oj skills rename <name> <to>     rename and rewrite [[links]] in other skills
    opendj oj skills history <name>         saved versions, newest first
    opendj oj skills restore <name> [version]  undo a delete, or save an earlier version again
    opendj oj skills lint <name> <description> <body-file|->   what the editor would warn about
    opendj view_open place=skills skill=<name>   open the skill editor on one skill (the bus verb)
    opendj oj approvals set all             every group, including groups a later update adds
    opendj oj duties                        what OJ is keeping watch on (such as a set it runs)
    opendj oj duties show <id>              one duty with its recent events
    opendj oj duties cancel <id>            stop watching (the music keeps playing)
    opendj oj plan                          the plan OJ keeps for the task in hand
    opendj oj plan clear                    clear it
    opendj oj conversation                  the whole OJ chat as the engine kept it
    opendj oj conversation new              start a new chat (the old one is archived)
    opendj oj model                         which model OJ calls, and the list to choose from
    opendj oj model set <id>                choose one of the listed models

Same route as the panel's Approvals button: ``/api/v1/assistant/approval-modes``.
Groups: playback, decks, transitions, library, view, duplicates, relocate, stems, usb.
Deleting tracks always asks, whatever is ticked.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from apps.opendj_cli import api_cli

APPROVALS_PATH = "/api/v1/assistant/approval-modes"
PLAN_PATH = "/api/v1/assistant/plan"
DUTIES_PATH = "/api/v1/assistant/duties"
CONVERSATION_PATH = "/api/v1/assistant/conversation"
MODEL_PATH = "/api/v1/assistant/model"
FEEDBACK_PATH = "/api/v1/assistant/feedback"
MEMORY_PATH = "/api/v1/assistant/memory"
SKILLS_PATH = "/api/v1/assistant/skills"
USAGE = (
    "usage: opendj oj approvals [set <group>... | set none | set all]\n"
    "       opendj oj model [set <id>]\n"
    "  groups: playback decks transitions library view duplicates relocate stems usb\n"
    "       opendj oj skills [show|delete|history <name> | save|lint <name> <description> <body-file|-> |\n"
    "                         rename <name> <to> | restore <name> [version]]\n"
    "       opendj oj duties [show <id> | cancel <id>]\n"
    "       opendj oj plan [clear]\n"
    "       opendj oj conversation [new]\n"
)


def _usage_error() -> int:
    sys.stderr.write(USAGE)
    return 2


def _model(args: list[str], lock: Path | None) -> int:
    if not args:
        return api_cli.run(["GET", MODEL_PATH], as_json=True, lock=lock)
    if args[0] != "set" or len(args) != 2:
        return _usage_error()
    return api_cli.run(["PUT", MODEL_PATH, "--json", json.dumps({"model": args[1]})], as_json=True, lock=lock)


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    subcommands = {
        "model": lambda args: _model(args, lock),
        "feedback": lambda args: _feedback(args, lock=lock),
        "memory": lambda args: _memory(args, lock=lock),
        "skills": lambda args: _skills(args, lock=lock),
        "duties": lambda args: _duties(args, lock=lock),
        "plan": lambda args: _plan(args, lock=lock),
        "conversation": lambda args: _conversation(args, lock=lock),
    }
    if rest and rest[0] in subcommands:
        return subcommands[rest[0]](list(rest[1:]))
    if not rest or rest[0] != "approvals":
        return _usage_error()
    args = list(rest[1:])
    if not args:
        return api_cli.run(["GET", APPROVALS_PATH], as_json=True, lock=lock)
    if args[0] != "set" or len(args) < 2:
        return _usage_error()
    groups: list[str] | str = [] if args[1:] == ["none"] else "all" if args[1:] == ["all"] else args[1:]
    body = json.dumps({"preapproved": groups})
    return api_cli.run(["PUT", APPROVALS_PATH, "--json", body], as_json=True, lock=lock)


def _feedback(args: list[str], *, lock: Path | None) -> int:
    if args[:1] == ["set"] and len(args) in (3, 4):
        body = {"state": args[2], "note": args[3] if len(args) == 4 else None}
        return api_cli.run(["PATCH", f"{FEEDBACK_PATH}/{args[1]}", "--json", json.dumps(body)], as_json=True, lock=lock)
    query: dict[str, str] = {}
    while args:
        if len(args) < 2 or args[0] not in ("--since", "--state"):
            return _usage_error()
        query[args[0][2:]] = args[1]
        args = args[2:]
    path = f"{FEEDBACK_PATH}?{urlencode(query)}" if query else FEEDBACK_PATH
    return api_cli.run(["GET", path], as_json=True, lock=lock)


def _memory(args: list[str], *, lock: Path | None) -> int:
    if not args:
        return api_cli.run(["GET", MEMORY_PATH], as_json=True, lock=lock)
    if args[0] == "add" and len(args) >= 2:
        body = json.dumps({"text": " ".join(args[1:])})
        return api_cli.run(["POST", MEMORY_PATH, "--json", body], as_json=True, lock=lock)
    if args[0] == "forget" and len(args) == 2:
        return api_cli.run(["DELETE", f"{MEMORY_PATH}/{args[1]}"], as_json=True, lock=lock)
    return _usage_error()


def _read_body(source: str) -> str:
    return sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")


def _skill_request(verb: str, rest: list[str]) -> tuple[str, str, dict[str, object] | None] | None:
    """``(method, path, body)`` for one ``opendj oj skills`` verb, or None for a usage error."""
    one = f"{SKILLS_PATH}/{rest[0]}" if rest else SKILLS_PATH
    shapes: dict[tuple[str, int], tuple[str, str, Any]] = {
        ("list", 0): ("GET", SKILLS_PATH, None),
        ("show", 1): ("GET", one, None),
        ("save", 3): ("PUT", one, lambda: {"description": rest[1], "body": _read_body(rest[2])}),
        ("delete", 1): ("DELETE", one, None),
        ("rename", 2): ("POST", f"{one}/rename", lambda: {"to": rest[1]}),
        ("history", 1): ("GET", f"{one}/history", None),
        ("restore", 1): ("POST", f"{one}/restore", lambda: {"version": None}),
        ("restore", 2): ("POST", f"{one}/restore", lambda: {"version": int(rest[1])}),
        ("lint", 3): (
            "POST",
            f"{SKILLS_PATH}/lint",
            lambda: {"name": rest[0], "description": rest[1], "body": _read_body(rest[2])},
        ),
    }
    shape = shapes.get((verb, len(rest)))
    if shape is None:
        return None
    method, path, make_body = shape
    return method, path, None if make_body is None else make_body()


def _skills(args: list[str], *, lock: Path | None) -> int:
    request = _skill_request(args[0], args[1:]) if args else _skill_request("list", [])
    if request is None:
        return _usage_error()
    method, path, body = request
    extra = ["--json", json.dumps(body)] if body is not None else []
    return api_cli.run([method, path, *extra], as_json=True, lock=lock)


def _duties(args: list[str], *, lock: Path | None) -> int:
    if not args:
        return api_cli.run(["GET", DUTIES_PATH], as_json=True, lock=lock)
    if len(args) == 2 and args[0] == "show":
        return api_cli.run(["GET", f"{DUTIES_PATH}/{args[1]}"], as_json=True, lock=lock)
    if len(args) == 2 and args[0] == "cancel":
        return api_cli.run(["POST", f"{DUTIES_PATH}/{args[1]}/cancel"], as_json=True, lock=lock)
    return _usage_error()


def _plan(args: list[str], *, lock: Path | None) -> int:
    if not args:
        return api_cli.run(["GET", PLAN_PATH], as_json=True, lock=lock)
    if args == ["clear"]:
        return api_cli.run(["DELETE", PLAN_PATH], as_json=True, lock=lock)
    return _usage_error()


def _conversation(args: list[str], *, lock: Path | None) -> int:
    if not args:
        return api_cli.run(["GET", CONVERSATION_PATH], as_json=True, lock=lock)
    if args == ["new"]:
        return api_cli.run(["DELETE", CONVERSATION_PATH], as_json=True, lock=lock)
    return _usage_error()


__all__ = [
    "APPROVALS_PATH",
    "CONVERSATION_PATH",
    "DUTIES_PATH",
    "FEEDBACK_PATH",
    "MEMORY_PATH",
    "MODEL_PATH",
    "PLAN_PATH",
    "SKILLS_PATH",
    "run",
]
