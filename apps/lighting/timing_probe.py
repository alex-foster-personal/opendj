"""LS1 timing probe: beat-to-packet error of the 30 Hz feed with lookahead scheduling on loopback (issue #9867).

Synthesises a two-deck engine ``state`` feed at 30 Hz from the template line in
``tests/lighting/fixtures/engine_state_lines.ndjson`` (the trace the issue names does not exist),
runs every line through ``apps.lighting.engine_feed.parse_state_line`` and
``apps.lighting.beat_clock.predict_beats`` with a lookahead, schedules one ArtDmx packet per beat
from an asyncio loop (``loop.call_at``), and sends it to 127.0.0.1. A receiver in a separate
process stamps ``time.monotonic_ns()`` as each packet arrives. ``CLOCK_MONOTONIC`` is system wide on
Linux and macOS, so the scheduled ``at_host_ns`` and the receive stamp share one clock.

Synthesised lines carry ``heard_in_ns = 0`` so ``at_host_ns`` is directly comparable with
``time.monotonic_ns()``; a real engine's ``heard_in_ns`` only shifts the target, it adds no jitter.

Usage:
    python -m apps.lighting.timing_probe --beats 2000
    python -m apps.lighting.timing_probe --beats 2000 --mode call_at_spin
    python -m apps.lighting.timing_probe --beats 2000 --gc off

Prints ONE JSON summary (sorted keys) to stdout: abs and signed error percentiles (median, p95,
p99, max, in ms), the per-beat split into timer lateness, send and wire time, GC pauses, feed tick
lag, the cause of every tail beat, the host block and a verdict (``python_ok`` or ``over_budget``).
Exit 0 when every beat was received exactly once, 1 when a beat is missing or doubled, 2 for bad
arguments. Over budget is a finding, not a failure.

Requirements:
    ✔︎ ✅ 🎯 the real feed path schedules the beats
        [if] a synthesised line is refused by parse_state_line [then] ⛔️
        [if] a synthesised line's DeckSample.host_time_ns differs from the feed stamp [then] ⛔️
    ✔︎ ✅ 🎯 every beat is accounted for
        [if] a beat sent is not received, or received twice, and the exit code is 0 [then] ⛔️
        [if] the packet beat id does not round-trip through encode_artdmx [then] ⛔️
    ✔︎ ✅ 🎯 stats and causes are exact
        [if] percentile disagrees with linear interpolation on a hand-built list [then] ⛔️
        [if] a tail beat overlapping a GC pause is not labelled gc [then] ⛔️
        [if] a tail beat whose timer fired late is not labelled timer [then] ⛔️

-Claude
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import gc
import json
import math
import multiprocessing
import os
import platform
import socket
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from apps.lighting.artnet import ARTDMX_HEADER_LENGTH, encode_artdmx, next_sequence, port_address
from apps.lighting.beat_clock import BeatEvent, predict_beats
from apps.lighting.engine_feed import parse_state_line
from apps.lighting.trace import TraceWriter

TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "tests" / "lighting" / "fixtures" / "engine_state_lines.ndjson"
NS_PER_MS = 1_000_000
UNIVERSE = port_address(0, 0, 1)
DMX_SLOTS = 16
STOP_DECK = 0xFF
SPIN_EARLY_NS = 2 * NS_PER_MS
GC_LEAD_NS = 5 * NS_PER_MS
DRAIN_S = 0.2
RECEIVER_TIMEOUT_S = 30.0
GRID_MARGIN_BEATS = 8


@dataclass(frozen=True)
class Config:
    beats: int
    bpm: float
    decks: int
    lookahead_ms: float
    feed_hz: float
    mode: str
    gc_mode: str
    port: int
    rows_out: Path | None
    trace_out: Path | None
    budget_p99_ms: float
    budget_max_ms: float


@dataclass
class BeatRow:
    deck: int
    beat_index: int
    at_host_ns: int
    fired_ns: int
    sent_ns: int
    late_at_schedule: bool
    recv_ns: int | None = None
    recv_count: int = 0

    @property
    def error_ms(self) -> float:
        assert self.recv_ns is not None
        return (self.recv_ns - self.at_host_ns) / NS_PER_MS

    @property
    def timer_late_ms(self) -> float:
        return (self.fired_ns - self.at_host_ns) / NS_PER_MS

    @property
    def send_ms(self) -> float:
        return (self.sent_ns - self.fired_ns) / NS_PER_MS

    @property
    def wire_ms(self) -> float:
        assert self.recv_ns is not None
        return (self.recv_ns - self.sent_ns) / NS_PER_MS


@dataclass
class RunState:
    rows: dict[tuple[int, int], BeatRow] = field(default_factory=dict)
    scheduled: dict[tuple[int, int], int] = field(default_factory=dict)
    prediction_drift_ns: int = 0
    late_at_schedule: int = 0
    extrapolated: int = 0
    sequence: int = 1
    tick_lag_ms: list[float] = field(default_factory=list)
    busy_windows: list[tuple[int, int]] = field(default_factory=list)
    gc_windows: list[tuple[int, int, int]] = field(default_factory=list)


# ----------------------------------------------------------------------------- grid


def beat_step_ms(bpm: float) -> float:
    return 60_000.0 / bpm


def synthetic_grid(bpm: float, beat_count: int, start_ms: float = 0.0) -> list[dict[str, float | int]]:
    """A constant-tempo beatgrid ``[{n, time_ms, bpm}]`` with ``n`` cycling 1..4."""
    step = beat_step_ms(bpm)
    return [{"n": i % 4 + 1, "time_ms": start_ms + i * step, "bpm": bpm} for i in range(beat_count)]


def deck_grid_offset_ms(deck: int, decks: int, bpm: float) -> float:
    """Decks are spread evenly across one beat so their beats never coincide."""
    return (deck - 1) * beat_step_ms(bpm) / decks


# ----------------------------------------------------------------------------- feed


def load_template(path: Path = TEMPLATE_PATH) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return json.loads(fh.readline())


def state_line(
    template: Mapping[str, Any], seq: int, now_ns: int, positions_ms: Sequence[float], rate: float
) -> dict[str, Any]:
    """One engine ``state`` line: decks 1..len(positions_ms) loaded and playing, the rest unloaded."""
    line = copy.deepcopy(dict(template))
    decks = line["decks"]
    while len(decks) < len(positions_ms):
        decks.append({**copy.deepcopy(decks[0]), "deck": len(decks) + 1})
    for deck in decks:
        index = int(deck["deck"]) - 1
        loaded = index < len(positions_ms)
        deck.update(loaded=loaded, playing=loaded, rate=rate if loaded else 0.0, tempo=rate)
        deck["position_ms"] = positions_ms[index] if loaded else 0.0
        if loaded:
            deck["duration_ms"] = max(float(deck["duration_ms"]), positions_ms[index] + 3_600_000.0)
    elapsed_s = now_ns / 1e9
    line.update(
        state_seq=seq,
        frame=int(elapsed_s * int(line["sample_rate"])),
        host_time_ns=now_ns,
        sent_ns=now_ns,
        heard_in_ns=0,
        engine_time_ns=now_ns,
    )
    return line


# ----------------------------------------------------------------------------- packet


def encode_beat_packet(deck: int, beat_index: int, nonce: int, sequence: int) -> bytes:
    """ArtDmx whose first slots carry deck (1 byte), beat index (4 bytes BE) and run nonce (4 bytes BE)."""
    data = bytes((deck,)) + beat_index.to_bytes(4, "big") + nonce.to_bytes(4, "big")
    return encode_artdmx(UNIVERSE, data.ljust(DMX_SLOTS, b"\x00"), sequence)


def decode_beat_packet(packet: bytes) -> tuple[int, int, int]:
    """(deck, beat_index, nonce) from a packet built by ``encode_beat_packet``."""
    data = packet[ARTDMX_HEADER_LENGTH:]
    if len(data) < 9:
        raise ValueError(f"packet too short for a beat id: {len(packet)} bytes")
    return data[0], int.from_bytes(data[1:5], "big"), int.from_bytes(data[5:9], "big")


# ----------------------------------------------------------------------------- receive


def _receive(port: int, nonce: int, conn: Connection) -> None:
    """Receiver process: bind, report the port, stamp every packet, return the stamps on STOP."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", port))
    sock.settimeout(RECEIVER_TIMEOUT_S)
    conn.send(sock.getsockname()[1])
    stamps: list[tuple[int, int, int]] = []
    foreign = 0
    while True:
        packet = sock.recv(2048)
        recv_ns = time.monotonic_ns()
        deck, beat_index, packet_nonce = decode_beat_packet(packet)
        if packet_nonce != nonce:
            foreign += 1
            continue
        if deck == STOP_DECK:
            break
        stamps.append((deck, beat_index, recv_ns))
    sock.close()
    conn.send({"stamps": stamps, "foreign": foreign})
    conn.close()


# ----------------------------------------------------------------------------- schedule and send


class Probe:
    """The sender side: feed task, beat scheduler and send callbacks on one asyncio loop."""

    def __init__(self, cfg: Config, sock: socket.socket, dest: tuple[str, int], nonce: int) -> None:
        self.cfg = cfg
        self.sock = sock
        self.dest = dest
        self.nonce = nonce
        self.state = RunState()
        self.sent = 0
        self.done = asyncio.Event()
        per_deck = math.ceil(cfg.beats / cfg.decks) + GRID_MARGIN_BEATS
        self.start_ms = 0.25 * beat_step_ms(cfg.bpm)
        self.grids = {
            d: synthetic_grid(cfg.bpm, per_deck, deck_grid_offset_ms(d, cfg.decks, cfg.bpm))
            for d in range(1, cfg.decks + 1)
        }

    def _send(self, event: BeatEvent, late_at_schedule: bool) -> None:
        if self.cfg.mode == "call_at_spin":
            while time.monotonic_ns() < event.at_host_ns:
                pass
        fired_ns = time.monotonic_ns()
        deck = int(event.deck)
        self.state.sequence = next_sequence(self.state.sequence)
        packet = encode_beat_packet(deck, event.beat_index, self.nonce, self.state.sequence)
        self.sock.sendto(packet, self.dest)
        sent_ns = time.monotonic_ns()
        self.state.rows[(deck, event.beat_index)] = BeatRow(
            deck, event.beat_index, event.at_host_ns, fired_ns, sent_ns, late_at_schedule
        )
        self.sent += 1
        if self.sent == self.cfg.beats:
            self.done.set()

    def _schedule(self, loop: asyncio.AbstractEventLoop, event: BeatEvent) -> None:
        key = (int(event.deck), event.beat_index)
        if key in self.state.scheduled:
            drift = abs(self.state.scheduled[key] - event.at_host_ns)
            self.state.prediction_drift_ns = max(self.state.prediction_drift_ns, drift)
            return
        if len(self.state.scheduled) >= self.cfg.beats:
            return
        self.state.scheduled[key] = event.at_host_ns
        self.state.extrapolated += event.extrapolated
        late = event.at_host_ns <= time.monotonic_ns()
        self.state.late_at_schedule += late
        wake_ns = event.at_host_ns - (SPIN_EARLY_NS if self.cfg.mode == "call_at_spin" else 0)
        loop.call_at(wake_ns / 1e9, self._send, event, late)

    async def feed(self, trace: TraceWriter | None) -> None:
        loop = asyncio.get_running_loop()
        template = load_template()
        period_ns = round(1e9 / self.cfg.feed_hz)
        t0_ns = time.monotonic_ns()
        tick = 0
        while not self.done.is_set():
            deadline_ns = t0_ns + tick * period_ns
            wait_s = (deadline_ns - time.monotonic_ns()) / 1e9
            if wait_s > 0:
                await asyncio.sleep(wait_s)
            now_ns = time.monotonic_ns()
            self.state.tick_lag_ms.append((now_ns - deadline_ns) / NS_PER_MS)
            elapsed_ms = (now_ns - t0_ns) / NS_PER_MS
            positions = [self.start_ms + elapsed_ms] * self.cfg.decks
            line = state_line(template, tick, now_ns, positions, 1.0)
            if trace is not None:
                trace.write(line, received_ns=now_ns)
            batch = parse_state_line(line, now_ns, {}, {})
            for frame in batch.decks:
                for event in predict_beats(self.grids[int(frame.sample.deck)], frame.sample, self.cfg.lookahead_ms):
                    self._schedule(loop, event)
            self.state.busy_windows.append((now_ns, time.monotonic_ns()))
            tick += 1

    def stop_packet(self) -> bytes:
        return encode_beat_packet(STOP_DECK, 0, self.nonce, 1)


# ----------------------------------------------------------------------------- causes


def _overlaps(windows: Sequence[tuple[int, ...]], lo_ns: int, hi_ns: int) -> bool:
    return any(w[0] <= hi_ns and w[1] >= lo_ns for w in windows)


def attribute_cause(
    row: BeatRow, gc_windows: Sequence[tuple[int, ...]], busy_windows: Sequence[tuple[int, ...]]
) -> str:
    """``gc`` if a collection ran near the target, ``event_loop`` if a feed tick held the loop at the
    target, else the largest of ``timer`` / ``send`` / ``wire`` lateness."""
    end_ns = max(row.fired_ns, row.at_host_ns)
    if _overlaps(gc_windows, row.at_host_ns - GC_LEAD_NS, end_ns):
        return "gc"
    if row.fired_ns > row.at_host_ns and _overlaps(busy_windows, row.at_host_ns, row.fired_ns):
        return "event_loop"
    parts = {"timer": abs(row.timer_late_ms), "send": abs(row.send_ms), "wire": abs(row.wire_ms)}
    return max(parts, key=lambda k: parts[k])


def attribute_causes(
    rows: Sequence[BeatRow],
    gc_windows: Sequence[tuple[int, ...]],
    busy_windows: Sequence[tuple[int, ...]],
    threshold_ms: float,
) -> dict[str, int]:
    """Counts by cause for received beats whose abs error is at or above ``threshold_ms``."""
    tail = [r for r in rows if r.recv_ns is not None and abs(r.error_ms) >= threshold_ms]
    return dict(Counter(attribute_cause(r, gc_windows, busy_windows) for r in tail))


# ----------------------------------------------------------------------------- stats


def percentile(values: Sequence[float], q: float) -> float:
    """Linear interpolation between closest ranks (numpy's default method); ``q`` in 0..100."""
    if not values:
        raise ValueError("percentile of an empty list")
    ordered = sorted(values)
    pos = (len(ordered) - 1) * q / 100.0
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def describe(values: Sequence[float]) -> dict[str, float]:
    return {
        "median": round(percentile(values, 50), 4),
        "p95": round(percentile(values, 95), 4),
        "p99": round(percentile(values, 99), 4),
        "max": round(max(values), 4),
    }


def summarize(rows: Sequence[BeatRow]) -> dict[str, Any]:
    """Counts plus percentiles of abs and signed error and of each lateness component."""
    received = [r for r in rows if r.recv_count >= 1]
    summary: dict[str, Any] = {
        "beats_sent": len(rows),
        "beats_received": len(received),
        "missing": sum(r.recv_count == 0 for r in rows),
        "doubled": sum(r.recv_count > 1 for r in rows),
    }
    if received:
        summary["error_ms"] = describe([abs(r.error_ms) for r in received])
        summary["signed_error_ms"] = describe([r.error_ms for r in received])
        summary["signed_error_ms"]["min"] = round(min(r.error_ms for r in received), 4)
        summary["timer_late_ms"] = describe([r.timer_late_ms for r in received])
        summary["send_ms"] = describe([r.send_ms for r in received])
        summary["wire_ms"] = describe([r.wire_ms for r in received])
    return summary


def join_stamps(rows: dict[tuple[int, int], BeatRow], stamps: Sequence[tuple[int, int, int]]) -> int:
    """Attach receive stamps to sent rows (first stamp wins); return the count of unknown beat ids."""
    unknown = 0
    for deck, beat_index, recv_ns in stamps:
        row = rows.get((deck, beat_index))
        if row is None:
            unknown += 1
            continue
        row.recv_count += 1
        if row.recv_ns is None:
            row.recv_ns = recv_ns
    return unknown


# ----------------------------------------------------------------------------- host


def _cpu_pressure() -> str | None:
    path = Path("/proc/pressure/cpu")
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8").splitlines()[0]


def host_block() -> dict[str, Any]:
    return {
        "platform": platform.platform(),
        "node": platform.node(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "loadavg": [round(x, 2) for x in os.getloadavg()],
        "cpu_pressure": _cpu_pressure(),
    }


# ----------------------------------------------------------------------------- main


def parse_args(argv: Sequence[str] | None) -> Config:
    p = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    p.add_argument("--beats", type=int, default=2000, help="total beats to emit across all decks")
    p.add_argument("--bpm", type=float, default=124.0)
    p.add_argument("--decks", type=int, default=2)
    p.add_argument("--lookahead-ms", type=float, default=100.0)
    p.add_argument("--feed-hz", type=float, default=30.0)
    p.add_argument("--mode", choices=("call_at", "call_at_spin"), default="call_at")
    p.add_argument("--gc", dest="gc_mode", choices=("on", "off"), default="on")
    p.add_argument("--port", type=int, default=0, help="UDP port on 127.0.0.1 (0 = pick a free one)")
    p.add_argument("--rows-out", type=Path, default=None, help="per-beat NDJSON rows")
    p.add_argument("--trace-out", type=Path, default=None, help="the synthesised feed as a lighting trace")
    p.add_argument("--budget-p99-ms", type=float, default=5.0)
    p.add_argument("--budget-max-ms", type=float, default=10.0)
    ns = p.parse_args(argv)
    if ns.beats < 1 or ns.bpm <= 0 or not 1 <= ns.decks <= 8 or ns.lookahead_ms <= 0 or ns.feed_hz <= 0:
        p.error("need --beats >= 1, --bpm > 0, 1 <= --decks <= 8, --lookahead-ms > 0, --feed-hz > 0")
    return Config(**vars(ns))


async def _run_sender(cfg: Config, dest: tuple[str, int], nonce: int) -> Probe:
    loop = asyncio.get_running_loop()
    if abs(loop.time() - time.monotonic()) > 0.001:
        raise RuntimeError("asyncio loop.time() is not time.monotonic(); at_host_ns cannot be scheduled with call_at")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe = Probe(cfg, sock, dest, nonce)
    trace_fh = cfg.trace_out.open("w", encoding="utf-8") if cfg.trace_out else None
    try:
        feed = asyncio.create_task(probe.feed(TraceWriter(trace_fh) if trace_fh else None))
        await probe.done.wait()
        await feed
        await asyncio.sleep(DRAIN_S)
        sock.sendto(probe.stop_packet(), dest)
    finally:
        sock.close()
        if trace_fh:
            trace_fh.close()
    return probe


def _gc_recorder(state: RunState) -> Any:
    started: list[int] = []

    def on_gc(phase: str, info: dict[str, int]) -> None:
        if phase == "start":
            started.append(time.monotonic_ns())
        elif phase == "stop":
            state.gc_windows.append((started.pop(), time.monotonic_ns(), info["generation"]))

    return on_gc


def run_probe(cfg: Config) -> dict[str, Any]:
    nonce = int.from_bytes(os.urandom(4), "big")
    ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe()
    receiver = ctx.Process(target=_receive, args=(cfg.port, nonce, child_conn), daemon=True)
    receiver.start()
    if not parent_conn.poll(RECEIVER_TIMEOUT_S):
        raise RuntimeError("receiver process did not report its port")
    dest = ("127.0.0.1", int(parent_conn.recv()))
    host_before = host_block()
    eta_s = math.ceil(cfg.beats / cfg.decks) * beat_step_ms(cfg.bpm) / 1000.0
    print(f"[INFO] {cfg.beats} beats over {cfg.decks} decks at {cfg.bpm} BPM: about {eta_s:.0f} s", file=sys.stderr)

    state_holder = RunState()
    recorder = _gc_recorder(state_holder)
    gc.callbacks.append(recorder)
    if cfg.gc_mode == "off":
        gc.disable()
    try:
        probe = asyncio.run(_run_sender(cfg, dest, nonce))
    finally:
        gc.enable()
        gc.callbacks.remove(recorder)
    probe.state.gc_windows = state_holder.gc_windows

    if not parent_conn.poll(RECEIVER_TIMEOUT_S):
        raise RuntimeError("receiver process did not return its stamps")
    result = parent_conn.recv()
    receiver.join(RECEIVER_TIMEOUT_S)
    state = probe.state
    unknown = join_stamps(state.rows, result["stamps"])
    rows = sorted(state.rows.values(), key=lambda r: r.sent_ns)
    if cfg.rows_out:
        with cfg.rows_out.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(asdict(r), sort_keys=True) + "\n")

    summary = summarize(rows)
    gc_pauses = [(w[1] - w[0]) / NS_PER_MS for w in state.gc_windows]
    summary.update(
        config={k: str(v) if isinstance(v, Path) else v for k, v in asdict(cfg).items()},
        host={"before": host_before, "after": host_block()},
        unknown_beat_ids=unknown,
        foreign_packets=result["foreign"],
        late_at_schedule=state.late_at_schedule,
        extrapolated=state.extrapolated,
        prediction_drift_ns=state.prediction_drift_ns,
        tick_lag_ms=describe(state.tick_lag_ms),
        feed_ticks=len(state.tick_lag_ms),
        gc={
            "collections": len(gc_pauses),
            "by_generation": dict(Counter(str(w[2]) for w in state.gc_windows)),
            "max_pause_ms": round(max(gc_pauses), 4) if gc_pauses else 0.0,
        },
    )
    if "error_ms" in summary:
        p99 = summary["error_ms"]["p99"]
        summary["causes_tail_p99"] = attribute_causes(rows, state.gc_windows, state.busy_windows, p99)
        summary["causes_over_budget"] = attribute_causes(rows, state.gc_windows, state.busy_windows, cfg.budget_p99_ms)
        within = p99 <= cfg.budget_p99_ms and summary["error_ms"]["max"] <= cfg.budget_max_ms
        summary["verdict"] = "python_ok" if within else "over_budget"
    else:
        summary["verdict"] = "no_beats_received"
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    cfg = parse_args(argv)
    summary = run_probe(cfg)
    print(json.dumps(summary, sort_keys=True))
    complete = summary["beats_sent"] == summary["beats_received"] == cfg.beats
    return 0 if complete and summary["doubled"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
