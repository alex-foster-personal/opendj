from __future__ import annotations

import queue
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import rtmidi


def _list_ports() -> tuple[rtmidi.MidiIn, list[str]]:
    midi_in = rtmidi.MidiIn()
    return midi_in, list(midi_in.get_ports())


def resolve_port(names: Sequence[str], needle: str) -> int:
    """Return the single index whose port name contains ``needle`` (case-insensitive)."""
    hits = [i for i, name in enumerate(names) if needle.lower() in name.lower()]
    if len(hits) == 1:
        return hits[0]
    listing = "\n".join(f"  [{i}] {name}" for i, name in enumerate(names)) or "  (none)"
    if not hits:
        raise SystemExit(f"error: no input port matching {needle!r}. Ports:\n{listing}")
    raise SystemExit(f"error: {len(hits)} input ports match {needle!r}; narrow it with --port. Ports:\n{listing}")


def _open_port(needle: str) -> tuple[rtmidi.MidiIn, str]:
    midi_in, names = _list_ports()
    if not names:
        raise SystemExit("error: CoreMIDI reports zero input ports. Is the controller attached?")
    index = resolve_port(names, needle)
    midi_in.open_port(index)
    # Realtime bytes are filtered here as well as in decode_message, so the
    # queue never fills with clock between polls.
    midi_in.ignore_types(sysex=True, timing=True, active_sense=True)
    return midi_in, names[index]


def _make_callback(events: queue.Queue[tuple[str, tuple[int, ...]]]) -> Callable[..., None]:
    def _on_message(event: tuple[Sequence[int], float], _data: Any = None) -> None:
        message, _delta = event
        events.put((_utc_now(), tuple(message)))

    return _on_message


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")
