"""Playlist offline pinning through the CloudSync UI's policy routes."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import UsageError, resolve_backend_base_url
from apps.opendj_cli.origin import EngineNotRunning
from apps.opendj_cli.refusal import fail

VERBS = ("pin-offline", "unpin-offline")
PINS_PATH = "/api/v1/cloudsync/playlist-pins"
APPLY_PATH = "/api/v1/cloudsync/policies/apply"
REQUEST_TIMEOUT_S = 60.0


class PinFailed(ValueError):
    """A refused request or an unconfirmed pin state."""

    def __init__(self, message: str, code: str = "request_failed") -> None:
        super().__init__(message)
        self.code = code


def _payload(response: httpx.Response) -> object:
    if not response.is_success:
        code = "request_failed"
        try:
            body = response.json()
            detail = body.get("detail") if isinstance(body, dict) else None
            if isinstance(detail, dict) and isinstance(detail.get("code"), str):
                code = detail["code"]
        except ValueError:
            pass
        raise PinFailed(f"HTTP {response.status_code}: {response.text}", code)
    return response.json()


def _readback(client: httpx.Client, base: str, machine_id: str, playlist_id: str) -> dict | None:
    rows = _payload(client.get(f"{base}{PINS_PATH}", params={"machine_id": machine_id}))
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("machine_id"), str)
        or not isinstance(row.get("playlist_id"), str)
        or row.get("mode") not in ("pinned", "cached", "stream", "excluded")
        for row in rows
    ):
        raise PinFailed("malformed playlist pin readback")
    matches = [row for row in rows if row["machine_id"] == machine_id and row["playlist_id"] == playlist_id]
    if len(matches) > 1:
        raise PinFailed("duplicate playlist pin readback")
    return matches[0] if matches else None


def _change(client: httpx.Client, base: str, verb: str, machine_id: str, playlist_id: str) -> dict:
    target = {"machine_id": machine_id, "playlist_id": playlist_id}
    pinned = verb == "pin-offline"
    if pinned:
        written = _payload(client.put(f"{base}{PINS_PATH}", json={**target, "mode": "pinned"}))
    else:
        written = _payload(
            client.post(f"{base}{APPLY_PATH}", json={"changes": {"removed_pins": [target]}, "dry_run": False})
        )
    try:
        if not isinstance(written, dict):
            raise PinFailed("malformed policy write response")
        if not pinned and written.get("written") is not True:
            raise PinFailed(f"policy removal was not written: {json.dumps(written)}")
        pin = _readback(client, base, machine_id, playlist_id)
        if pinned and (pin is None or pin.get("mode") != "pinned" or pin != written):
            raise PinFailed("stored playlist pin does not match the accepted write")
        if not pinned and pin is not None:
            raise PinFailed("playlist pin is still present")
    except (ValueError, httpx.HTTPError) as error:
        raise PinFailed(
            f"{error}; write may already have succeeded; pin state is unconfirmed",
            getattr(error, "code", "request_failed"),
        ) from error
    return {**target, "pinned": pinned, "pin": pin}


def run(verb: str, rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"opendj playlist {verb}", allow_abbrev=False)
    parser.add_argument("playlist_id")
    parser.add_argument("--machine-id", required=True)
    try:
        args = parser.parse_args(list(rest))
    except SystemExit:
        return fail(as_json, "usage", parser.format_usage().strip(), EXIT_FAILED)
    if verb not in VERBS or not args.playlist_id.strip() or not args.machine_id.strip():
        return fail(as_json, "usage", "playlist id and --machine-id must be nonempty", EXIT_FAILED)
    try:
        base = resolve_backend_base_url(lock_path=lock).base_url.rstrip("/")
        with httpx.Client(timeout=REQUEST_TIMEOUT_S) as client:
            result = _change(client, base, verb, args.machine_id, args.playlist_id)
    except (UsageError, EngineNotRunning) as error:
        return fail(as_json, "engine_not_running", str(error), EXIT_NO_ENGINE)
    except (ValueError, httpx.HTTPError) as error:
        return fail(as_json, getattr(error, "code", "request_failed"), str(error), EXIT_FAILED)
    if as_json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        state = "pinned offline" if result["pinned"] else "unpinned"
        print(f"playlist {args.playlist_id} on machine {args.machine_id}: {state}")
    return EXIT_CONFIRMED
