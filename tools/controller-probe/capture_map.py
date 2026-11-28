from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from capture_decode import message_kind
from capture_model import ExpectedControl, ExpectedMap


def _control_from_dict(raw: Mapping[str, Any]) -> ExpectedControl:
    return ExpectedControl(
        id=raw["id"],
        name=raw["name"],
        fig=raw["fig"],
        section=raw["section"],
        deck=raw["deck"],
        shift=raw["shift"],
        ch=raw["ch"],
        kind=raw["kind"],
        code=raw["code"],
        status=raw["status"],
    )


def build_reverse_index(
    controls: Iterable[ExpectedControl],
) -> dict[tuple[int, int], ExpectedControl]:
    """Index controls by the exact wire pair the hardware will send."""
    index: dict[tuple[int, int], ExpectedControl] = {}
    for control in controls:
        index.setdefault((control.status, control.code), control)
    return index


def lookup_control(index: Mapping[tuple[int, int], ExpectedControl], status: int, code: int) -> ExpectedControl | None:
    """Reverse-look-up one wire pair. Exact match only, never a near miss."""
    return index.get((status, code))


def is_accounted_for(index: Mapping[tuple[int, int], ExpectedControl], status: int, code: int) -> bool:
    """Is this pair explained by the map, either directly or as a known release?

    The expected map lists the note-ON status for every button and no note-OFF
    rows at all, so a plain ``lookup_control`` marks every button RELEASE as an
    unknown wire. That would bury the genuinely unknown pairs under one EXTRA
    line per button pressed. A note-off is therefore accounted for when its
    own channel's note-on is mapped at the same code; anything else is not.
    """
    if lookup_control(index, status, code) is not None:
        return True
    if message_kind(status) == "note_off":
        note_on_status = (status & 0x0F) | 0x90
        return lookup_control(index, note_on_status, code) is not None
    return False


def load_expected_map(path: Path) -> ExpectedMap:
    """Load and index the expected map, failing loud on a missing or short file."""
    if not path.is_file():
        raise SystemExit(f"error: expected map not found at {path}")
    payload = path.read_bytes()
    doc = json.loads(payload.decode("utf-8"))
    controls = tuple(_control_from_dict(row) for row in doc["controls"])
    if not controls:
        raise SystemExit(f"error: expected map {path} holds zero controls")
    return ExpectedMap(
        path=path,
        sha256=hashlib.sha256(payload).hexdigest(),
        device=doc["device"],
        controls=controls,
        index=build_reverse_index(controls),
    )


def filter_controls(
    controls: Sequence[ExpectedControl],
    section: str | None = None,
    deck: int | None = None,
    no_shift: bool = False,
    ids: Sequence[str] | None = None,
) -> tuple[ExpectedControl, ...]:
    """Narrow the walk, preserving expected-map file order."""
    selected = list(controls)
    if section is not None:
        selected = [c for c in selected if c.section == section]
    if deck is not None:
        selected = [c for c in selected if c.deck == deck]
    if no_shift:
        selected = [c for c in selected if not c.shift]
    if ids:
        wanted = list(ids)
        known = {c.id for c in controls}
        missing = [i for i in wanted if i not in known]
        if missing:
            raise SystemExit(f"error: unknown control ids: {', '.join(missing)}")
        selected = [c for c in selected if c.id in set(wanted)]
    return tuple(selected)
