"""STEM-43: stem cache status, enforce and settings via the running engine HTTP API."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from typing import Any


def _engine_url() -> str:
    from apps.stems.cli import _engine_url as resolve

    return resolve()


def _request_json(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    timeout_s: float = 30.0,
) -> tuple[int, dict[str, Any] | None]:
    url = f"{_engine_url()}{path}"
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            if not isinstance(payload, dict):
                print(f"engine {method} {path}: expected JSON object", file=sys.stderr)
                return 1, None
            return 0, payload
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"engine {method} {path} failed ({exc.code}): {detail}", file=sys.stderr)
        return 1, None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        base = _engine_url()
        print(f"engine unreachable at {base}: {exc}", file=sys.stderr)
        return 1, None


def _print_json(doc: dict[str, Any]) -> None:
    print(json.dumps(doc, indent=2))


def run_cache_status(*, fail_on_low_disk: bool) -> int:
    code, payload = _request_json("GET", "/api/v1/stems/cache/status")
    if code != 0 or payload is None:
        return code
    _print_json(payload)
    if fail_on_low_disk and payload.get("state") == "low_disk":
        return 3
    return 0


def run_cache_enforce(*, dry_run: bool) -> int:
    code, payload = _request_json("POST", "/api/v1/stems/cache/enforce", {"dry_run": dry_run})
    if code != 0 or payload is None:
        return code
    _print_json(payload)
    return 0


def run_cache_settings() -> int:
    code, payload = _request_json("GET", "/api/v1/stems/cache/settings")
    if code != 0 or payload is None:
        return code
    _print_json(payload)
    return 0


def cmd_cache_status(args: argparse.Namespace) -> int:
    return run_cache_status(fail_on_low_disk=bool(args.fail_on_low_disk))


def cmd_cache_enforce(args: argparse.Namespace) -> int:
    return run_cache_enforce(dry_run=bool(args.dry_run))


def cmd_cache_settings(_args: argparse.Namespace) -> int:
    return run_cache_settings()


__all__ = [
    "cmd_cache_enforce",
    "cmd_cache_settings",
    "cmd_cache_status",
    "run_cache_enforce",
    "run_cache_settings",
    "run_cache_status",
]
