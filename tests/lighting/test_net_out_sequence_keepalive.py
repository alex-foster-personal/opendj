"""NetOut's sACN sequence wrap, idle keep-alive and stop, through the output loop itself (L24, #11793).

[if] NetOut skips a sequence across the wrap, goes silent on a held look, or sends after terminating [then] receivers drop the stream, [else stop].

`_send` is replaced by a recorder and `tick(n, now)` runs on explicit scheduled times: no socket
traffic and no real sleep.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest

from apps.lighting import monitor
from apps.lighting.net_out import TERMINATE_PACKETS, TICK_PERIOD_S, NetOut
from apps.lighting.settings import NetOutSettings
from apps.lighting.universe import KEEPALIVE_MAX_S

TERMINATED = 0x40
CHANGING_FRAMES = 258


class _Held:
    """A frame source: a new frame every tick until `hold()`, then the same frame."""

    def __init__(self) -> None:
        self.held: bytes | None = None

    def __call__(self, _universe: int, tick: int) -> bytes:
        return self.held if self.held is not None else bytes([tick % 256, tick // 256]) + bytes(510)

    def hold(self, tick: int) -> None:
        self.held = self(1, tick)


Sent = list[tuple[float, monitor.DmxFrame]]


@pytest.fixture
def loop() -> Iterator[tuple[NetOut, _Held, Sent, Callable[[int], None]]]:
    source = _Held()
    out = NetOut(NetOutSettings(protocol="sacn", universes=(1,), sacn_destination="127.0.0.1", sacn_port=5568), source)
    sent: list[tuple[float, monitor.DmxFrame]] = []
    clock = {"now": 0.0}
    out._send = lambda packet, _address: sent.append((clock["now"], monitor.decode_e131_data(packet)))  # type: ignore[method-assign]

    def _tick(n: int) -> None:
        clock["now"] = n * TICK_PERIOD_S
        out.tick(n, clock["now"])

    try:
        yield out, source, sent, _tick
    finally:
        out._sock.close()


def _changing_ticks(tick: Callable[[int], None]) -> None:
    for n in range(CHANGING_FRAMES):
        tick(n)


def test_258_changing_frames_wrap_the_sequence_once(loop) -> None:
    """[if] 258 changing frames tick at 1/44 s steps [then] the sequences run 0..255 then 0, 1, the first frame's repeats sharing 0, [else stop]."""
    _out, _source, sent, tick = loop
    _changing_ticks(tick)
    sequences = [frame.sequence for _t, frame in sent]
    assert sequences[:3] == [0, 0, 0], "the first frame's repeat sends share one sequence"
    collapsed = [s for i, s in enumerate(sequences) if i == 0 or s != sequences[i - 1]]
    assert collapsed == [*range(256), 0, 1]


def test_a_held_frame_keeps_alive_within_the_keepalive_ceiling(loop) -> None:
    """[if] one frame is held for 2.0 s of scheduled ticks [then] at least two packets go out and no gap exceeds KEEPALIVE_MAX_S, [else stop]."""
    _out, source, sent, tick = loop
    _changing_ticks(tick)
    source.hold(CHANGING_FRAMES)
    start = CHANGING_FRAMES * TICK_PERIOD_S
    held_ticks = int(2.0 / TICK_PERIOD_S)
    for n in range(CHANGING_FRAMES, CHANGING_FRAMES + held_ticks + 1):
        tick(n)
    times = [t for t, _f in sent if t >= start]
    assert len(times) >= 2
    gaps = [b - a for a, b in zip([start, *times], times, strict=False)]
    assert max(gaps) <= KEEPALIVE_MAX_S


def test_terminate_after_a_held_frame_sends_only_the_terminated_packets_last(loop) -> None:
    """[if] terminate runs after the held frame [then] exactly TERMINATE_PACKETS more go out, Stream_Terminated, and last, [else stop]."""
    out, source, sent, tick = loop
    _changing_ticks(tick)
    source.hold(CHANGING_FRAMES)
    for n in range(CHANGING_FRAMES, CHANGING_FRAMES + 50):
        tick(n)
    before = len(sent)
    assert not any((frame.options or 0) & TERMINATED for _t, frame in sent)
    out.terminate()
    tail = [frame for _t, frame in sent[before:]]
    assert len(tail) == TERMINATE_PACKETS
    assert all((frame.options or 0) & TERMINATED for frame in tail)
    assert all(frame.universe == 1 for frame in tail)
