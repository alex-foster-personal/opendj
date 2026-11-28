"""Forced-command gate for agentbox read-only crate pulls from the Air.

Install this module as the ``command=`` restriction on the dedicated
crate media-sync public key (``KEY_COMMENT``).  The key may ask the owner to build a crate
plan or run rsync in sender mode from approved roots.  It cannot obtain a
shell, write Mac files, forward ports, or select another command.

This module always runs AS the owner (installed as the SSH forced command in
the owner Mac's own ``authorized_keys``), so the owner's checkout and media
roots are derived from ``$HOME`` rather than hardcoded (#910). A second,
legacy home whose media was never fully migrated is optional and configured
via ``MDT_LEGACY_SOURCE_HOMES`` (os.pathsep-separated absolute home paths);
leaving it unset simply grants no legacy roots rather than guessing one.
"""

from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

OWNER_REPO = Path.home() / "code" / "music-dj-tools"
OWNER_PYTHON = OWNER_REPO / ".venv" / "bin" / "python"
RSYNC = Path("/usr/bin/rsync")

#: Optional legacy home(s) still holding media that was never migrated to
#: the current $HOME. No personal name is hardcoded here (#910); unset means
#: no legacy roots are granted (fails closed, matching the safe direction).
LEGACY_SOURCE_HOMES_ENV = "MDT_LEGACY_SOURCE_HOMES"


def _home_source_roots(home: Path) -> tuple[Path, ...]:
    return (
        home / "Music",
        home / "Documents",
        home / "Library" / "Pioneer" / "rekordbox" / "share",
    )


def _legacy_home_paths(raw: str) -> tuple[Path, ...]:
    return tuple(Path(entry) for entry in raw.split(os.pathsep) if entry)


def _legacy_source_roots() -> tuple[Path, ...]:
    raw = os.environ.get(LEGACY_SOURCE_HOMES_ENV, "")
    roots: list[Path] = []
    for home in _legacy_home_paths(raw):
        roots.extend(_home_source_roots(home))
    return tuple(roots)


ALLOWED_SOURCE_ROOTS = _home_source_roots(Path.home()) + _legacy_source_roots()
PLAN_COMMAND = "mdt-crate-plan"
#: Comment on the generated authorized_keys line. Names the key's role, not a
#: host (#5639); it used to be ``agentbox-media-sync``. sshd ignores comments,
#: so a line installed under the old one keeps working until it is regenerated.
KEY_COMMENT = "crate-media-sync"
PLAN_VALUE_FLAGS = frozenset({"--playlist", "--stable-ids", "--crate-root", "--map"})
PLAN_BOOLEAN_FLAGS = frozenset({"--preload1", "--full"})
FORBIDDEN_RSYNC_OPTIONS = frozenset({"--delete", "--remove-source-files", "--write-devices"})


class GateDenied(ValueError):
    """The dedicated key requested something outside its read-only contract."""


def authorized_key_line(public_key: str) -> str:
    parts = public_key.strip().split()
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise GateDenied("expected one ssh-ed25519 public key")
    restrictions = (
        "no-agent-forwarding,no-port-forwarding,no-pty,no-user-rc,"
        "no-X11-forwarding,"
        f'command="cd {OWNER_REPO} && exec {OWNER_PYTHON} '
        '-m apps.agentbox.crate_owner_ssh_gate"'
    )
    return f"{restrictions} {parts[0]} {parts[1]} {KEY_COMMENT}"


def _allowed_source(path: str) -> bool:
    candidate = Path(path).resolve(strict=False)
    return any(candidate == root or candidate.is_relative_to(root) for root in ALLOWED_SOURCE_ROOTS)


def plan_args(tokens: list[str]) -> list[str]:
    if not tokens or tokens[0] != PLAN_COMMAND:
        raise GateDenied("not the crate-plan command")
    args: list[str] = []
    index = 1
    while index < len(tokens):
        flag = tokens[index]
        if flag in PLAN_BOOLEAN_FLAGS:
            args.append(flag)
            index += 1
            continue
        if flag not in PLAN_VALUE_FLAGS or index + 1 >= len(tokens):
            raise GateDenied(f"crate-plan flag denied: {flag}")
        args.extend((flag, tokens[index + 1]))
        index += 2
    return args


def rsync_sender_args(tokens: list[str]) -> list[str]:
    if not tokens or Path(tokens[0]).name != "rsync":
        raise GateDenied("not rsync")
    args = tokens[1:]
    if len(args) < 4 or args[0:2] != ["--server", "--sender"]:
        raise GateDenied("rsync must be server sender mode")
    if "." not in args:
        raise GateDenied("rsync sender lacks path separator")
    separator = args.index(".")
    sources = args[separator + 1 :]
    if len(sources) != 1 or not _allowed_source(sources[0]):
        raise GateDenied("rsync source is outside approved owner roots")
    if any(arg in FORBIDDEN_RSYNC_OPTIONS for arg in args):
        raise GateDenied("rsync mutation option denied")
    return args


def execute(original_command: str) -> None:
    tokens = shlex.split(original_command)
    if tokens and tokens[0] == PLAN_COMMAND:
        args = plan_args(tokens)
        os.chdir(OWNER_REPO)
        os.execv(
            OWNER_PYTHON,
            [
                str(OWNER_PYTHON),
                "-m",
                "apps.webui.crate_sync",
                "--dry-run",
                "--local",
                "--json",
                *args,
            ],
        )
    args = rsync_sender_args(tokens)
    os.execv(RSYNC, [str(RSYNC), *args])


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 2 and args[0] == "--authorized-key":
        try:
            public_key = Path(args[1]).read_text(encoding="utf-8")
            sys.stdout.write(authorized_key_line(public_key) + "\n")
        except (GateDenied, OSError) as exc:
            sys.stderr.write(f"cannot render authorized key: {exc}\n")
            return 2
        return 0
    if args:
        sys.stderr.write("usage: crate_owner_ssh_gate [--authorized-key PATH]\n")
        return 2
    original = os.environ.get("SSH_ORIGINAL_COMMAND", "")
    try:
        execute(original)
    except (GateDenied, OSError, ValueError) as exc:
        sys.stderr.write(f"agentbox crate pull denied: {exc}\n")
        return 126
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
