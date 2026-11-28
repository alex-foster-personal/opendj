"""``opendj cloud``: the CLI twin of Settings > Cloud offload (OFFLOAD-16557).

    opendj cloud credentials
    opendj cloud configure [--account-id X] [--key-id Y] [--bucket Z] [--secret-stdin]
    opendj cloud test

``configure --secret-stdin`` reads the secret access key from stdin (one line),
never from argv. Each verb is one call to ``/api/v1/offload/credentials`` on the
running engine, the same routes the Settings section calls.

-Claude
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import IO, Any

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail as _fail

CREDENTIALS_PATH = "/api/v1/offload/credentials"
REQUEST_TIMEOUT_S = 30.0
USAGE = "usage: opendj cloud credentials | configure [--account-id X] [--key-id Y] [--bucket Z] [--secret-stdin] | test"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opendj cloud", description=__doc__.splitlines()[0])
    parser.add_argument("verb", choices=("credentials", "configure", "test"))
    parser.add_argument("--account-id")
    parser.add_argument("--key-id")
    parser.add_argument("--bucket")
    parser.add_argument("--secret-stdin", action="store_true", help="read the secret access key from stdin")
    return parser


def request_for(args: argparse.Namespace, stdin: IO[str]) -> tuple[str, str, dict[str, Any] | None]:
    """(method, path, body) for one parsed verb; ValueError on a bad combination."""
    if args.verb == "credentials":
        return "GET", CREDENTIALS_PATH, None
    if args.verb == "test":
        return "POST", f"{CREDENTIALS_PATH}/test", None
    body: dict[str, Any] = {
        key: value
        for key, value in (("account_id", args.account_id), ("access_key_id", args.key_id), ("bucket", args.bucket))
        if value is not None
    }
    if args.secret_stdin:
        secret = stdin.readline().strip()
        if not secret:
            raise ValueError("--secret-stdin read a blank line")
        body["secret_access_key"] = secret
    if not body:
        raise ValueError("configure needs at least one of --account-id, --key-id, --bucket, --secret-stdin")
    return "PUT", CREDENTIALS_PATH, body


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None, stdin: IO[str] | None = None) -> int:
    try:
        args = _parser().parse_args(list(rest))
        method, path, body = request_for(args, stdin or sys.stdin)
    except SystemExit:
        return _fail(as_json, "usage", USAGE, EXIT_FAILED)
    except ValueError as error:
        return _fail(as_json, "usage", str(error), EXIT_FAILED)
    try:
        base = resolve_backend_base_url(lock_path=lock).base_url.rstrip("/")
        with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
            response = client.request(method, f"{base}{path}", json=body)
    except (UsageError, EngineNotRunning) as error:
        return _fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except httpx.HTTPError as error:
        return _fail(as_json, "request_failed", str(error), EXIT_FAILED)
    if not response.is_success:
        return _fail(
            as_json, "request_failed", f"{method} {path} returned {response.status_code}: {response.text}", EXIT_FAILED
        )
    payload = response.json()
    print(json.dumps(payload, indent=2))
    if args.verb == "test" and not payload.get("ok"):
        return EXIT_FAILED
    return EXIT_CONFIRMED


__all__ = ["request_for", "run"]
