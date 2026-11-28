from __future__ import annotations

import argparse
import json
import queue
import sys
from pathlib import Path
from typing import Any

from capture_decode import decode_message
from capture_diff import build_diff_report, compute_verdict, _format_observed
from capture_map import filter_controls, load_expected_map, lookup_control
from capture_midi import _list_ports, _make_callback, _open_port, _utc_now
from capture_model import DEFAULT_MAP_PATH, DEFAULT_PORT_NEEDLE
from capture_walk import (
    _KeyPoller,
    _await_control,
    _cbreak_stdin,
    _drain,
    _prompt_for,
    _write_capture,
)

import rtmidi


def cmd_ports(_args: argparse.Namespace) -> int:
    _midi_in, names = _list_ports()
    if not names:
        print(
            "error: CoreMIDI reports zero input ports. Is the controller attached?",
            file=sys.stderr,
        )
        return 2
    for i, name in enumerate(names):
        print(f"[{i}] {name}")
    print(f"{len(names)} input port(s)")
    return 0


def cmd_sniff(args: argparse.Namespace) -> int:
    expected_map = load_expected_map(args.map)
    midi_in, port_name = _open_port(args.port)
    events: queue.Queue[tuple[str, tuple[int, ...]]] = queue.Queue()
    midi_in.set_callback(_make_callback(events))
    print(f"listening on {port_name!r} against {expected_map.path.name} (Ctrl-C to stop)")
    mapped: set[tuple[int, int]] = set()
    unmapped: set[tuple[int, int]] = set()
    try:
        while True:
            try:
                stamp, data = events.get(timeout=0.2)
            except queue.Empty:
                continue
            decoded = decode_message(data)
            if decoded is None:
                continue
            pair = (decoded.status, decoded.code)
            control = lookup_control(expected_map.index, *pair)
            if control is None:
                unmapped.add(pair)
                label = "UNMAPPED"
            else:
                mapped.add(pair)
                label = f"{control.id} ({control.name})"
            raw = " ".join(f"{b:02X}" for b in data)
            print(
                f"{stamp}  {raw:<12}  {decoded.kind} ch{decoded.channel} "
                f"code {decoded.code} value {decoded.value}  {label}"
            )
    except KeyboardInterrupt:
        print()
    finally:
        midi_in.close_port()
    print(f"distinct pairs: mapped {len(mapped)} / unmapped {len(unmapped)}")
    return 0


def cmd_capture(args: argparse.Namespace) -> int:
    expected_map = load_expected_map(args.map)
    selected = filter_controls(
        expected_map.controls,
        section=args.section,
        deck=args.deck,
        no_shift=args.no_shift,
        ids=[i.strip() for i in args.ids.split(",") if i.strip()] if args.ids else None,
    )
    if not selected:
        sections = sorted({c.section for c in expected_map.controls})
        raise SystemExit(f"error: filters selected zero controls. Sections in the map: {', '.join(sections)}")
    midi_in, port_name = _open_port(args.port)
    events: queue.Queue[tuple[str, tuple[int, ...]]] = queue.Queue()
    midi_in.set_callback(_make_callback(events))
    doc: dict[str, Any] = {
        "device": expected_map.device,
        "port": port_name,
        "map_path": str(expected_map.path),
        "map_sha256": expected_map.sha256,
        "started_utc": _utc_now(),
        "entries": [],
    }
    _write_capture(args.out, doc)
    print(f"capturing {len(selected)} control(s) from {port_name!r} into {args.out}")
    print("keys: Enter or s = skip, b = back one, q = save and quit")
    position = 0
    try:
        with _cbreak_stdin():
            keys = _KeyPoller()
            while position < len(selected):
                control = selected[position]
                print(_prompt_for(control, position + 1, len(selected)))
                _drain(events)
                action, observed = _await_control(control, events, keys)
                if action == "back":
                    position = max(0, position - 1)
                    if doc["entries"]:
                        doc["entries"].pop()
                    _write_capture(args.out, doc)
                    continue
                expected = {
                    "status": control.status,
                    "ch": control.ch,
                    "code": control.code,
                    "kind": control.kind,
                }
                verdict = compute_verdict(expected, observed, action == "skipped")
                doc["entries"].append(
                    {
                        "id": control.id,
                        "expected": expected,
                        "observed": observed,
                        "verdict": verdict,
                    }
                )
                _write_capture(args.out, doc)
                print(f"    -> {verdict}: {_format_observed(observed)}")
                if action == "quit":
                    break
                position += 1
    except KeyboardInterrupt:
        print()
    finally:
        midi_in.close_port()
    _write_capture(args.out, doc)
    print(f"wrote {len(doc['entries'])} entr(ies) to {args.out}")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    expected_map = load_expected_map(args.map)
    if not args.capture.is_file():
        raise SystemExit(f"error: capture file not found at {args.capture}")
    capture = json.loads(args.capture.read_text(encoding="utf-8"))
    report = build_diff_report(capture, expected_map)
    widths = (
        max([len("id")] + [len(r.control_id) for r in report.rows]),
        max([len("expected")] + [len(r.expected_text) for r in report.rows]),
        max([len("observed")] + [len(r.observed_text) for r in report.rows]),
    )
    header = f"{'id':<{widths[0]}} | {'expected':<{widths[1]}} | {'observed':<{widths[2]}} | verdict"
    print(header)
    print("-" * len(header))
    for row in report.rows:
        print(
            f"{row.control_id:<{widths[0]}} | {row.expected_text:<{widths[1]}} | "
            f"{row.observed_text:<{widths[2]}} | {row.verdict}"
        )
    for status, code in report.extras:
        print(f"EXTRA 0x{status:02X}/{code} matches no expected control")
    print(report.summary_line)
    return 1 if report.mismatch else 0
