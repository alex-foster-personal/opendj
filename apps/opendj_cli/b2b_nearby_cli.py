"""``opendj b2b_nearby``: B2BNEAR-05 parity for the B2B partner tab's Nearby list.

One row per panel action in ``NEARBY_ROUTES`` (the MCP tools in ``mcp_b2b_nearby_tools``
call the same rows): list the Open DJs nearby (waits for a fresh Bonjour scan), turn
"accepting requests" on or off, Ask to B2B / cancel, list the requests waiting here,
Accept / Decline one, and Reconnect the remembered partner.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from apps.opendj_cli import EXIT_FAILED
from apps.opendj_cli.link_cli import PAIRING_NETWORK_TIMEOUT_S, REQUEST_TIMEOUT_S, _call, _fail

USAGE = (
    "b2b_nearby list | accepting on|off | ask <id> | cancel | requests | accept <request_id> | "
    "decline <request_id> | reconnect <id>"
)
#: action -> (method, path template, takes an argument, timeout). ``{arg}`` is the argument.
NEARBY_ROUTES: dict[str, tuple[str, str, bool, float]] = {
    "list": ("GET", "/api/v1/b2b/nearby?wait=true", False, PAIRING_NETWORK_TIMEOUT_S),
    "accepting": ("PUT", "/api/v1/b2b/nearby/settings", True, PAIRING_NETWORK_TIMEOUT_S),
    "ask": ("POST", "/api/v1/b2b/nearby/request", True, PAIRING_NETWORK_TIMEOUT_S),
    "cancel": ("DELETE", "/api/v1/b2b/nearby/request", False, PAIRING_NETWORK_TIMEOUT_S),
    "requests": ("GET", "/api/v1/b2b/nearby/requests", False, REQUEST_TIMEOUT_S),
    "accept": ("POST", "/api/v1/b2b/nearby/requests/{arg}/accept", True, PAIRING_NETWORK_TIMEOUT_S),
    "decline": ("POST", "/api/v1/b2b/nearby/requests/{arg}/decline", True, PAIRING_NETWORK_TIMEOUT_S),
    "reconnect": ("POST", "/api/v1/b2b/nearby/reconnect", True, PAIRING_NETWORK_TIMEOUT_S),
}
_ACCEPTING = {"on": True, "off": False}


def _body(action: str, arg: str | None) -> dict[str, Any] | None:
    if action == "accepting":
        return {"accepting": _ACCEPTING[str(arg)]}
    if action in ("ask", "reconnect"):
        return {"id": arg}
    return None


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    args = list(rest)
    action = args.pop(0) if args else ""
    if action not in NEARBY_ROUTES:
        return _fail(as_json, "usage", f"usage: opendj {USAGE}", EXIT_FAILED)
    method, path, takes_arg, timeout_s = NEARBY_ROUTES[action]
    if len(args) != (1 if takes_arg else 0) or (action == "accepting" and args[0] not in _ACCEPTING):
        return _fail(as_json, "usage", f"usage: opendj {USAGE}", EXIT_FAILED)
    arg = args[0] if takes_arg else None
    return _call(method, path.format(arg=arg), _body(action, arg), as_json=True, lock=lock, timeout_s=timeout_s)
