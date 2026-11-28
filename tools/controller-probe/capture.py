#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "python-rtmidi>=1.5,<2",
# ]
# ///
"""Live MIDI capture probe for DDJ-FLX4 map adjudication (onboarding tier T3).

The runtime map at ``apps/webui/frontend/src/lib/rb/midi/maps/ddj-flx4.ts`` and
the expected map beside this file are THEORY-FIRST: both were derived from the
vendor MIDI message list PDF, and no wire in either has been confirmed against
the hardware. This CLI is the instrument that confirms them. It is the
agent-native equivalent of the in-app learn wizard in
``private-path-redacted`` section 3.4.

Subcommands::

    ports    list CoreMIDI input ports
    sniff    stream decoded inbound messages with expected-map reverse lookup
    capture  walk the expected controls one at a time and record the wire bytes
    diff     compare a capture file to the expected map; exit 1 on any mismatch

Usage::

    uv run tools/controller-probe/capture.py ports
    uv run tools/controller-probe/capture.py sniff
    uv run tools/controller-probe/capture.py capture --out .tmp/flx4-deck1.json \
        --section deck --deck 1
    uv run tools/controller-probe/capture.py diff .tmp/flx4-deck1.json

File requirements (mini-PRD):

* R1 list input ports, fail loud when CoreMIDI reports none. ✔︎ ✅ 🎯
  - [if] no MIDI device is attached [then] ``ports`` exits nonzero naming the
    empty port list, rather than printing an empty table and exiting 0.
  - [if] one or more ports exist [then] each is printed with its index.
* R2 open exactly one port by substring, never guess. ✔︎ ✅ 🎯
  - [if] the needle matches zero ports [then] exit nonzero listing every
    candidate name.
  - [if] the needle matches more than one port [then] exit nonzero listing the
    matches, rather than silently taking the first.
* R3 decode and reverse-look-up every non-realtime inbound message. ✔︎ ✅ 🎯
  - [if] a clock byte (status >= 0xF8) arrives [then] it is dropped, so a
    controller sending clock cannot flood the log.
  - [if] a message's (status, code) is absent from the expected map [then] the
    line reads UNMAPPED rather than being attributed to a neighbor.
* R4 guided capture writes a crash-safe JSON record. ✔︎ ✅ 🎯
  - [if] the walk is quit at step k [then] the file on disk holds the k-1
    completed entries and exits 0.
  - [if] a 14-bit CC sends MSB and LSB [then] both (status, data1) pairs appear
    in the entry's observed list.
* R5 diff is a gate, not a report. ✔︎ ✅ 🎯
  - [if] any entry mismatches [then] the process exits 1.
  - [if] an observed pair matches no expected control at all [then] it is
    listed as EXTRA rather than dropped.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

_PROBE_DIR = Path(__file__).resolve().parent
if str(_PROBE_DIR) not in sys.path:
    sys.path.insert(0, str(_PROBE_DIR))

from capture_cli import cmd_capture, cmd_diff, cmd_ports, cmd_sniff  # noqa: E402
from capture_decode import (  # noqa: E402, F401
    decode_message,
    is_note_release,
    is_realtime,
    message_kind,
)
from capture_diff import build_diff_report, compute_verdict  # noqa: E402, F401
from capture_map import filter_controls, is_accounted_for, load_expected_map, lookup_control  # noqa: E402, F401
from capture_midi import resolve_port  # noqa: E402, F401
from capture_model import (  # noqa: E402, F401
    DEFAULT_MAP_PATH,
    DEFAULT_PORT_NEEDLE,
    Decoded,
    DiffReport,
    DiffRow,
    ExpectedControl,
    ExpectedMap,
    VERDICT_MATCH,
    VERDICT_MISMATCH,
    VERDICT_SKIPPED,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="capture.py", description="Live MIDI capture probe for controller map adjudication."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ports", help="list CoreMIDI input ports").set_defaults(func=cmd_ports)

    sniff = sub.add_parser("sniff", help="stream decoded inbound messages")
    sniff.add_argument("--map", type=Path, default=DEFAULT_MAP_PATH)
    sniff.add_argument("--port", default=DEFAULT_PORT_NEEDLE, help="port name substring")
    sniff.set_defaults(func=cmd_sniff)

    capture = sub.add_parser("capture", help="guided walk of the expected controls")
    capture.add_argument("--out", type=Path, required=True)
    capture.add_argument("--map", type=Path, default=DEFAULT_MAP_PATH)
    capture.add_argument("--port", default=DEFAULT_PORT_NEEDLE, help="port name substring")
    capture.add_argument("--section", default=None, help="deck, mixer, browse, performance, effect")
    capture.add_argument("--deck", type=int, default=None, choices=(1, 2))
    capture.add_argument("--no-shift", action="store_true", help="exclude +SHIFT rows")
    capture.add_argument("--ids", default=None, help="comma separated control ids")
    capture.set_defaults(func=cmd_capture)

    diff = sub.add_parser("diff", help="grade a capture file against the expected map")
    diff.add_argument("capture", type=Path)
    diff.add_argument("--map", type=Path, default=DEFAULT_MAP_PATH)
    diff.set_defaults(func=cmd_diff)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    # Line buffering, always: `sniff` and `capture` are live instruments whose
    # output is routinely piped to a log or a `timeout`. Block buffering there
    # means a killed process flushes nothing, and a silent log reads exactly
    # like a port that never opened.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    args = _build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
