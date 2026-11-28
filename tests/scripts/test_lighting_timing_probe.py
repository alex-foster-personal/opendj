"""Tests for apps/lighting/timing_probe.py (LS1 spike, issue #9867).

No timing thresholds are asserted: CI hosts are loaded, so only structure and exact arithmetic are checked.

[if] synthetic_grid spacing or bar numbering is wrong [then] fail, [else stop].
[if] a synthesised state line is refused by parse_state_line or shifts host time [then] fail, [else stop].
[if] the packet beat id does not round-trip [then] fail, [else stop].
[if] percentile, summarize or attribute_causes disagree with hand-built rows [then] fail, [else stop].
[if] a short live run does not receive every beat exactly once [then] fail, [else stop].
"""

from __future__ import annotations

import json

import pytest

from apps.lighting.engine_feed import parse_state_line
from apps.lighting.timing_probe import (
    BeatRow,
    attribute_causes,
    decode_beat_packet,
    encode_beat_packet,
    load_template,
    main,
    percentile,
    state_line,
    summarize,
    synthetic_grid,
)

MS = 1_000_000


def _row(beat: int, at_ms: float, fired_ms: float, sent_ms: float, recv_ms: float | None, count: int = 1) -> BeatRow:
    return BeatRow(
        deck=1,
        beat_index=beat,
        at_host_ns=int(at_ms * MS),
        fired_ns=int(fired_ms * MS),
        sent_ns=int(sent_ms * MS),
        late_at_schedule=False,
        recv_ns=None if recv_ms is None else int(recv_ms * MS),
        recv_count=count,
    )


def test_synthetic_grid_spacing_and_bar_numbers() -> None:
    grid = synthetic_grid(120.0, 9, start_ms=10.0)
    assert [b["time_ms"] for b in grid] == [10.0 + 500.0 * i for i in range(9)]
    assert [b["n"] for b in grid] == [1, 2, 3, 4, 1, 2, 3, 4, 1]


def test_state_line_parses_with_host_time_equal_to_feed_stamp() -> None:
    now_ns = 7_000_000_000
    line = state_line(load_template(), 3, now_ns, [1000.0, 2000.0], 1.0)
    batch = parse_state_line(line, now_ns, {}, {})
    assert [f.sample.deck for f in batch.decks] == ["1", "2"]
    assert [f.sample.position_ms for f in batch.decks] == [1000.0, 2000.0]
    assert all(f.sample.host_time_ns == now_ns and f.sample.playing for f in batch.decks)


def test_state_line_adds_decks_beyond_the_template() -> None:
    line = state_line(load_template(), 0, 1, [0.0] * 5, 1.0)
    assert len(parse_state_line(line, 1, {}, {}).decks) == 5


def test_beat_packet_round_trip() -> None:
    packet = encode_beat_packet(2, 70_000, 0xDEADBEEF, 9)
    assert packet[:8] == b"Art-Net\x00"
    assert decode_beat_packet(packet) == (2, 70_000, 0xDEADBEEF)


def test_percentile_is_linear_interpolation() -> None:
    values = [float(v) for v in range(1, 101)]
    assert percentile(values, 50) == pytest.approx(50.5)
    assert percentile(values, 99) == pytest.approx(99.01)
    assert percentile(values, 100) == 100.0
    with pytest.raises(ValueError):
        percentile([], 50)


def test_summarize_counts_missing_and_doubled() -> None:
    rows = [
        _row(0, 100.0, 100.5, 100.6, 101.0),
        _row(1, 200.0, 200.0, 200.1, 203.0, count=2),
        _row(2, 300.0, 300.0, 300.1, None, count=0),
    ]
    s = summarize(rows)
    assert (s["beats_sent"], s["beats_received"], s["missing"], s["doubled"]) == (3, 2, 1, 1)
    assert s["error_ms"]["median"] == pytest.approx(2.0)
    assert s["error_ms"]["max"] == pytest.approx(3.0)
    assert s["timer_late_ms"]["max"] == pytest.approx(0.5)


def test_attribute_causes_labels_gc_timer_and_event_loop() -> None:
    rows = [
        _row(0, 100.0, 108.0, 108.1, 108.2),  # GC window at 99..107
        _row(1, 200.0, 209.0, 209.1, 209.2),  # timer fired late, nothing else running
        _row(2, 300.0, 307.0, 307.1, 307.2),  # feed tick held the loop at the target
        _row(3, 400.0, 400.0, 400.1, 400.2),  # on time: below threshold
    ]
    gc_windows = [(int(99 * MS), int(107 * MS), 0)]
    busy_windows = [(int(299 * MS), int(306 * MS))]
    assert attribute_causes(rows, gc_windows, busy_windows, 5.0) == {"gc": 1, "timer": 1, "event_loop": 1}


def test_short_live_run_receives_every_beat_once(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--beats", "24", "--bpm", "720", "--port", "0"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["beats_received"] == summary["beats_sent"] == 24
    assert summary["doubled"] == 0
    assert summary["verdict"] in {"python_ok", "over_budget"}
    assert {"error_ms", "host", "timer_late_ms", "wire_ms", "causes_tail_p99"} <= summary.keys()
