"""``opendj midi-maps``: installed controller maps over the daemon's MIDI routes (issue #10096).

PRD-CTRL-02 agent parity: every mapping step the MIDI panel does is a verb here, over
``apps/webui/server/routes/midi_maps.py``. ``export`` and ``import`` move one map document as a
file, the way Mixxx keeps mappings on disk (mimicked). ``install FILE`` is ``import FILE``.

Exit codes follow ``apps/opendj_cli/__init__.py``: 0 done, 1 an HTTP error (a 404 says not found,
a 422 prints the daemon's message, which names the binding), 2 no engine, 3 a 412, 4 a 409.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.api_cli import REQUEST_TIMEOUT_S, exit_for_status, resolve_backend_base_url
from apps.opendj_cli.catalog import MIDI_MAPS_USAGE
from apps.opendj_cli.origin import EngineNotRunning, unreachable
from apps.opendj_cli.refusal import fail as _fail

MAPS_PATH = "/api/v1/midi/maps"
CATALOG_PATH = "/api/v1/midi/catalog"


class _HttpRefusal(Exception):
    """A request that did not succeed: the exit code and the message to print."""

    def __init__(self, code: str, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


def _daemon_message(response: httpx.Response) -> str:
    """The daemon's own words for a refusal: ``detail.message``, ``detail``, or the body."""
    try:
        body = response.json()
    except json.JSONDecodeError:
        return response.text.strip() or f"HTTP {response.status_code}"
    detail = body.get("detail", body) if isinstance(body, dict) else body
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        return str(detail["message"])
    if isinstance(detail, str):
        return detail
    return json.dumps(detail, sort_keys=True)


def _request(
    method: str, path: str, *, lock: Path | None, body: Any = None, params: dict[str, str] | None = None
) -> Any:
    try:
        target = resolve_backend_base_url(lock_path=lock)
    except EngineNotRunning as error:
        raise _HttpRefusal("engine_not_running", str(error), EXIT_NO_ENGINE) from error
    url = f"{target.base_url.rstrip('/')}{path}"
    try:
        with httpx.Client(timeout=REQUEST_TIMEOUT_S, trust_env=False) as client:
            response = client.request(method, url, headers={"Accept": "application/json"}, json=body, params=params)
    except (httpx.TransportError, httpx.TimeoutException) as error:
        if target.origin is not None:
            raise _HttpRefusal("engine_unreachable", str(unreachable(target.origin, error)), EXIT_NO_ENGINE) from error
        raise _HttpRefusal("request_failed", str(error), EXIT_FAILED) from error
    if 200 <= response.status_code < 300:
        return None if response.status_code == 204 or not response.content else response.json()
    code = "not_found" if response.status_code == 404 else "http_error"
    message = f"{method} {path} returned {response.status_code}: {_daemon_message(response)}"
    raise _HttpRefusal(code, message, exit_for_status(response.status_code))


def _map_path(map_id: str) -> str:
    return f"{MAPS_PATH}/{map_id}"


def _list_text(body: dict[str, Any]) -> str:
    maps = body.get("maps", [])
    if not maps:
        return "no controller maps are installed"
    rows = [("id", "vendor", "model", "nameMatch", "bindings", "provenance")]
    for row in maps:
        provenance = ", ".join(f"{tier} {count}" for tier, count in sorted(row["provenance"].items()))
        rows.append((row["id"], row["vendor"], row["model"], row["nameMatch"], str(row["bindingCount"]), provenance))
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(c.ljust(widths[i]) for i, c in enumerate(r)).rstrip() for r in rows)


def _catalog_text(body: dict[str, Any]) -> str:
    lines = [f"{d['id']}  {d['brand']} {d['model']}  [{d['quality']}]" for d in body.get("devices", [])]
    counts = ", ".join(f"{grade} {n}" for grade, n in sorted(body.get("counts", {}).items()))
    return "\n".join([*lines, f"store: {counts}" if counts else "store: empty"])


def _summary_text(doc: dict[str, Any]) -> str:
    return f"installed {doc['id']}: {doc['vendor']} {doc['model']} ({len(doc.get('bindings', []))} bindings)"


def _read_doc(path_text: str) -> dict[str, Any]:
    path = Path(path_text)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise _HttpRefusal("usage", f"no such map file: {path}", EXIT_FAILED) from error
    except json.JSONDecodeError as error:
        raise _HttpRefusal("usage", f"{path} is not JSON: {error}", EXIT_FAILED) from error
    if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or not doc["id"]:
        raise _HttpRefusal("usage", f"{path} has no map id; a map document carries its own id", EXIT_FAILED)
    return doc


def _option(rest: list[str], flag: str) -> str | None:
    """Pop ``--flag VALUE`` (or ``--flag=VALUE``) from ``rest``; None when absent."""
    for index, token in enumerate(rest):
        if token == flag:
            if index + 1 >= len(rest):
                raise _HttpRefusal("usage", f"{flag} needs a value; {MIDI_MAPS_USAGE}", EXIT_FAILED)
            value = rest[index + 1]
            del rest[index : index + 2]
            return value
        if token.startswith(flag + "="):
            del rest[index]
            return token.split("=", 1)[1]
    return None


def _one(rest: list[str], what: str) -> str:
    if len(rest) != 1:
        raise _HttpRefusal("usage", f"expected one {what}; {MIDI_MAPS_USAGE}", EXIT_FAILED)
    return rest[0]


def _run(verb: str, rest: list[str], *, as_json: bool, lock: Path | None) -> int:
    if verb == "list":
        if rest:
            raise _HttpRefusal("usage", f"list takes no arguments; {MIDI_MAPS_USAGE}", EXIT_FAILED)
        body = _request("GET", MAPS_PATH, lock=lock)
        print(json.dumps(body, indent=2, sort_keys=True) if as_json else _list_text(body))
    elif verb == "show":
        body = _request("GET", _map_path(_one(rest, "map id")), lock=lock)
        print(json.dumps(body, indent=2, sort_keys=True))
    elif verb == "export":
        out = _option(rest, "--out")
        if out is None:
            raise _HttpRefusal("usage", f"export needs --out FILE; {MIDI_MAPS_USAGE}", EXIT_FAILED)
        body = _request("GET", _map_path(_one(rest, "map id")), lock=lock)
        Path(out).write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"exported": body["id"], "path": out}) if as_json else f"exported {body['id']} to {out}")
    elif verb in ("import", "install"):
        doc = _read_doc(_one(rest, "map file"))
        body = _request("PUT", _map_path(doc["id"]), lock=lock, body=doc)
        print(json.dumps(body, indent=2, sort_keys=True) if as_json else _summary_text(body))
    elif verb == "remove":
        map_id = _one(rest, "map id")
        _request("DELETE", _map_path(map_id), lock=lock)
        print(json.dumps({"removed": map_id}) if as_json else f"removed {map_id}")
    elif verb == "catalog":
        query = _option(rest, "--q")
        if rest:
            raise _HttpRefusal("usage", f"catalog takes only --q TEXT; {MIDI_MAPS_USAGE}", EXIT_FAILED)
        body = _request("GET", CATALOG_PATH, lock=lock, params={"q": query} if query else None)
        print(json.dumps(body, indent=2, sort_keys=True) if as_json else _catalog_text(body))
    else:
        raise _HttpRefusal("usage", f"unknown midi-maps verb {verb!r}; {MIDI_MAPS_USAGE}", EXIT_FAILED)
    return EXIT_CONFIRMED


def run(tokens: Sequence[str], *, as_json: bool, lock: Path | None) -> int:
    """Run ``opendj midi-maps <verb> ...``; returns the exit code."""
    rest = [token for token in tokens if token != "--json"]
    as_json = as_json or len(rest) != len(tokens)
    if not rest:
        return _fail(as_json, "usage", MIDI_MAPS_USAGE, EXIT_FAILED)
    verb, *args = rest
    try:
        return _run(verb, args, as_json=as_json, lock=lock)
    except _HttpRefusal as refusal:
        return _fail(as_json, refusal.code, str(refusal), refusal.exit_code)
