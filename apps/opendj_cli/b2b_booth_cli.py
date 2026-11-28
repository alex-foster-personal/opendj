"""``opendj b2b_booth``: B2BBOOTH-18 agent parity for the shared booth (private-path-redacted v3).

Every intent goes to the ENGINE, exactly as the page's own intents do (S1b: the engine decides).

    opendj b2b_booth [state]                       GET    /api/v1/b2b/booth
    opendj b2b_booth start [this|partner]          POST   /api/v1/b2b/booth/start     (B2BBOOTH-121: both laptops open; audio laptop)
    opendj b2b_booth open [inviter|joiner]         POST   /api/v1/b2b/booth/open
    opendj b2b_booth close                         DELETE /api/v1/b2b/booth           (ends it on both laptops)
    opendj b2b_booth op '<json op>'                POST   /api/v1/b2b/booth/intent    {kind: op, op}
    opendj b2b_booth grab <unit>                   POST   /api/v1/b2b/booth/intent    {op: grab, phase: ask}
    opendj b2b_booth release <unit>                POST   /api/v1/b2b/booth/intent    {op: release}
    opendj b2b_booth yield|refuse <unit>           POST   /api/v1/b2b/booth/intent    (answer a grab of a unit you hold)
    opendj b2b_booth loop-off <deck>               POST   /api/v1/b2b/booth/intent    {op: loop_off}
    opendj b2b_booth onair inviter|joiner          POST   /api/v1/b2b/booth/intent    {op: onair}
    opendj b2b_booth control <unit> <ctl> <value>  POST   /api/v1/b2b/booth/intent    {kind: control}
    opendj b2b_booth lock-half on|off              PUT    /api/v1/b2b/booth/settings  {lock_half_on_turn}
    opendj b2b_booth audio-laptop inviter|joiner   PUT    /api/v1/b2b/booth/settings  {audio_laptop}
    opendj b2b_booth two-outputs on|off            PUT    /api/v1/b2b/booth/settings  {two_outputs}
    opendj b2b_booth log [since]                   GET    /api/v1/b2b/booth/log
    opendj b2b_booth transfer                      GET    /api/v1/b2b/booth/transfer  (B2BBOOTH-48)
    opendj b2b_booth quality                       GET    /api/v1/b2b/booth/quality   (B2BBOOTH-98: the page tap's drains)
    opendj b2b_booth quality-clear                 DELETE /api/v1/b2b/booth/quality   (empty the ring before a run)
    opendj b2b_booth describe <stable_id>          GET    /api/v1/b2b/booth/describe/<stable_id>  (B2BBOOTH-103)

Units: deck:1..deck:4, strip:1..strip:4, xfader, master. Controls: tempo, pitch_bend, jog, trim,
eq.low|mid|high, filter, fader, xfader, master_gain, fx.<slot>.on|amount. Prints the engine's JSON
answer; exits non-zero on any HTTP failure (a refusal is 409 naming the engine's reason, a
disabled booth 403 naming the flag).
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import quote

from apps.opendj_cli import EXIT_FAILED
from apps.opendj_cli.link_cli import _call, _fail

BASE = "/api/v1/b2b/booth"
UNITS = (*(f"deck:{d}" for d in range(1, 5)), *(f"strip:{d}" for d in range(1, 5)), "xfader", "master")
USAGE = (
    "b2b_booth [state] | start [this|partner] | open [inviter|joiner] | close | op '<json>' | grab|release|yield|refuse <unit> | "
    "loop-off <deck> | onair inviter|joiner | control <unit> <ctl> <value> | lock-half on|off | "
    "audio-laptop inviter|joiner | two-outputs on|off | log [since] | transfer | quality | quality-clear | describe <stable_id>"
)
_ON_OFF = {"on": True, "off": False}
_SIDES = ("inviter", "joiner")


class BoothUsage(ValueError):
    pass


def _intent_op(op: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    return "POST", f"{BASE}/intent", {"kind": "op", "op": op}


def _intent_verb(verb: str, tail: list[str]) -> tuple[str, str, dict[str, Any]] | None:
    """The verbs that become one ``POST /intent``, or None when ``verb`` is not one of them."""
    if verb == "op" and len(tail) == 1:
        try:
            return _intent_op(json.loads(tail[0]))
        except json.JSONDecodeError as error:
            raise BoothUsage(f"op needs a JSON object: {error}") from error
    if verb in ("grab", "release", "yield", "refuse") and len(tail) == 1 and tail[0] in UNITS:
        return _intent_op({"op": verb, "unit": tail[0]} | ({"phase": "ask"} if verb == "grab" else {}))
    if verb == "loop-off" and len(tail) == 1 and tail[0] in ("1", "2", "3", "4"):
        return _intent_op({"op": "loop_off", "deck": int(tail[0])})
    if verb == "onair" and len(tail) == 1 and tail[0] in _SIDES:
        return _intent_op({"op": "onair", "side": tail[0]})
    if verb == "control" and len(tail) == 3 and tail[0] in UNITS:
        try:
            value = float(tail[2])
        except ValueError as error:
            raise BoothUsage(f"control value must be a number, got {tail[2]!r}") from error
        if not math.isfinite(value):
            raise BoothUsage(f"control value must be finite, got {tail[2]!r}")
        return "POST", f"{BASE}/intent", {"kind": "control", "unit": tail[0], "ctl": tail[1], "value": value}
    return None


def _settings_verb(verb: str, tail: list[str]) -> tuple[str, str, dict[str, Any]] | None:
    if len(tail) != 1:
        return None
    if verb == "lock-half" and tail[0] in _ON_OFF:
        return "PUT", f"{BASE}/settings", {"lock_half_on_turn": _ON_OFF[tail[0]]}
    if verb == "audio-laptop" and tail[0] in _SIDES:
        return "PUT", f"{BASE}/settings", {"audio_laptop": tail[0]}
    if verb == "two-outputs" and tail[0] in _ON_OFF:
        return "PUT", f"{BASE}/settings", {"two_outputs": _ON_OFF[tail[0]]}
    return None


#: Verbs that take no argument and map to one route each.
_NO_ARG_VERBS: dict[str, tuple[str, str]] = {
    "state": ("GET", BASE),
    "close": ("DELETE", BASE),
    "transfer": ("GET", f"{BASE}/transfer"),
    "quality": ("GET", f"{BASE}/quality"),
    "quality-clear": ("DELETE", f"{BASE}/quality"),
}


def request_for(rest: Sequence[str]) -> tuple[str, str, dict[str, Any] | None]:
    """``(method, path, body)`` for one ``opendj b2b_booth`` invocation, or ``BoothUsage``."""
    args = list(rest)
    verb = args[0] if args else "state"
    tail = args[1:]
    if verb in _NO_ARG_VERBS and not tail:
        method, path = _NO_ARG_VERBS[verb]
        return method, path, None
    if verb == "start" and len(tail) <= 1 and (not tail or tail[0] in ("this", "partner")):
        return "POST", f"{BASE}/start", {"audio_laptop": tail[0] if tail else "this"}
    if verb == "open" and len(tail) <= 1 and (not tail or tail[0] in _SIDES):
        return "POST", f"{BASE}/open", {"side": tail[0]} if tail else {}
    if verb == "log" and len(tail) <= 1 and (not tail or tail[0].isdigit()):
        return "GET", f"{BASE}/log?since={tail[0] if tail else 0}", None
    if verb == "describe" and len(tail) == 1:
        return "GET", f"{BASE}/describe/{quote(tail[0], safe='')}", None
    mapped = _intent_verb(verb, tail) or _settings_verb(verb, tail)
    if mapped is None:
        raise BoothUsage(f"usage: opendj {USAGE}")
    return mapped


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """``opendj b2b_booth ...``: one booth route per verb; always prints the engine's JSON."""
    del as_json  # the answer is always one JSON document
    try:
        method, path, body = request_for(rest)
    except BoothUsage as error:
        return _fail(True, "usage", str(error), EXIT_FAILED)
    return _call(method, path, body, as_json=True, lock=lock)
