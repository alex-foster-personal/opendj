"""Booth transfer pacing window tests.

[if] pacing window behaviour regresses [then] these assertions fail, [else stop].
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.requirement(f"B2BBOOTH-{n}") for n in range(40, 49)]

import hashlib
import threading
from pathlib import Path

import pytest

from apps.b2b_session import booth_transfer as bt
from apps.b2b_session.peer_usb import PeerUsbError
from apps.b2b_session import peer_usb_cache as cache
from tests.b2b_session.booth_transfer_support import (
    LENDER_ID,
    Lender,
    SID,
    _RecordingWindow,
    _audio,
)


class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _pacer() -> tuple[bt.Pacer, _Clock]:
    clock = _Clock()
    return bt.Pacer(enabled=True, clock=clock), clock


def _fill(pacer: bt.Pacer) -> None:
    """The streams use the whole window (window-limited), then the bytes arrive."""
    pacer.acquire(pacer.window)
    pacer.release(pacer.window)


def test_the_window_shrinks_when_queueing_delay_persists_and_grows_below() -> None:
    pacer, _clock = _pacer()
    for _ in range(5):
        pacer.on_rtt(10.0)  # idle base
    start = pacer.window
    assert start == bt.CFG.WINDOW_START_BYTES, "no change while no transfer is active"
    pacer.begin()
    high = 10.0 + bt.CFG.TARGET_QDELAY_MS * 3
    pacer.on_rtt(high)
    assert pacer.window == start and pacer.cuts == 0, "one sample over the target may be a lost probe"
    pacer.on_rtt(high)
    assert pacer.window < start and pacer.cuts == 1, "two in a row are a queue"
    for _ in range(3):
        pacer.on_rtt(high)
    assert pacer.window < start * 0.75 and pacer.cuts == 4
    low = pacer.window
    pacer.on_rtt(11.0)
    for _ in range(10):
        _fill(pacer)
        pacer.on_rtt(11.0)
    assert pacer.window > low * 1.5
    pacer.end()


def test_isolated_retransmit_spikes_never_cut_the_window() -> None:
    """At 1% loss a probe now and then waits out a TCP retransmit (hundreds of ms); that is
    loss, not a queue, and cutting on it starved the transfer (rig round 4)."""
    pacer, _clock = _pacer()
    pacer.on_rtt(50.0)
    pacer.begin()
    for i in range(60):
        _fill(pacer)
        pacer.on_rtt(600.0 if i % 7 == 3 else 51.0)
    assert pacer.cuts == 0 and pacer.window > bt.CFG.WINDOW_START_BYTES * 2
    pacer.end()


def test_the_window_holds_exactly_at_the_target() -> None:
    pacer, _clock = _pacer()
    pacer.on_rtt(10.0)
    pacer.begin()
    for _ in range(bt.CFG.DELAY_FILTER):
        _fill(pacer)
        pacer.on_rtt(10.0 + bt.CFG.TARGET_QDELAY_MS)
    held = pacer.window
    for _ in range(5):
        _fill(pacer)
        pacer.on_rtt(10.0 + bt.CFG.TARGET_QDELAY_MS)
    assert pacer.window == held and pacer.cuts == 0


def test_the_window_grows_only_while_the_streams_fill_it() -> None:
    """Congestion window validation (RFC 7661): a loss-limited or idle transfer that does not
    use its window must not inflate it, or the first loss-free moment floods the queue."""
    pacer, _clock = _pacer()
    pacer.on_rtt(10.0)
    pacer.begin()
    for _ in range(10):
        half = pacer.window // 2
        pacer.acquire(half)
        pacer.release(half)
        pacer.on_rtt(10.0)
    assert pacer.window == bt.CFG.WINDOW_START_BYTES, "half-used: never grown"
    for _ in range(5):
        _fill(pacer)
        pacer.on_rtt(10.0)
    assert pacer.window > bt.CFG.WINDOW_START_BYTES, "filled: grown"
    pacer.end()


def test_the_window_never_passes_its_maximum() -> None:
    pacer, _clock = _pacer()
    pacer.on_rtt(10.0)
    pacer.begin()
    for _ in range(400):
        _fill(pacer)
        pacer.on_rtt(10.0)
    assert pacer.window == bt.CFG.WINDOW_MAX_BYTES


def test_acquire_blocks_past_the_window_and_release_unblocks_it() -> None:
    pacer, _clock = _pacer()
    pacer.window = 100_000
    pacer.acquire(80_000)
    got = threading.Event()
    waiter = threading.Thread(target=lambda: (pacer.acquire(40_000), got.set()), daemon=True)
    waiter.start()
    assert not got.wait(0.3), "a grant past the window waits"
    pacer.release(30_000)
    assert got.wait(2.0), "released bytes make room"
    assert pacer.outstanding == 90_000
    pacer.release(90_000)
    assert pacer.outstanding == 0
    pacer.acquire(500_000)
    assert pacer.outstanding == 500_000, "with nothing outstanding one grant always proceeds (no deadlock)"


def test_acquire_gives_up_on_cancel() -> None:
    pacer, _clock = _pacer()
    pacer.window = 10
    pacer.acquire(10)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(PeerUsbError) as gone:
        pacer.acquire(10, cancel)
    assert gone.value.code == "VUSB_PEER_UNREACHABLE"


def test_chunk_size_splits_the_window_across_streams_within_bounds() -> None:
    pacer, _clock = _pacer()
    pacer.window = 16 * 300_000
    assert pacer.chunk_bytes(16) == 300_000
    pacer.window = 1
    assert pacer.chunk_bytes(16) == bt.CFG.CHUNK_MIN_BYTES
    pacer.window = 10**9
    assert pacer.chunk_bytes(16) == bt.CFG.CHUNK_MAX_BYTES


def test_the_base_round_trip_is_the_lowest_of_the_recent_minutes() -> None:
    pacer, clock = _pacer()
    pacer.on_rtt(8.0)
    clock.t += 60 * (bt.CFG.BASE_HISTORY_MIN + 1)
    pacer.on_rtt(30.0)
    assert pacer.base_rtt_ms() == 30.0, "a minimum older than the base history is forgotten"
    pacer.on_rtt(25.0)
    assert pacer.base_rtt_ms() == 25.0


def test_a_disabled_pacer_never_changes_its_window_and_is_never_used_to_gate() -> None:
    clock = _Clock()
    pacer = bt.Pacer(enabled=False, clock=clock)
    pacer.on_rtt(10.0)
    pacer.begin()
    for _ in range(5):
        pacer.on_rtt(200.0)
    assert pacer.window == bt.CFG.WINDOW_START_BYTES
    assert pacer.status()["mode"] == "off"
    assert pacer.status()["qdelay_ms"] == 190.0, "the instrument still measures with pacing off"
    assert (
        bt.BoothTransfers(
            Path("/nonexistent"),
            peer=lambda: ("", {}),
            find_owned=lambda *_: None,
            peer_lender_id=lambda: LENDER_ID,
            pacing=False,
            probe=False,
        )._window()
        is None
    )


def test_the_pacer_refuses_a_bad_round_trip() -> None:
    with pytest.raises(ValueError, match="finite"):
        bt.Pacer(enabled=True).on_rtt(float("nan"))


def test_a_windowed_download_never_has_more_requested_than_the_window(
    tmp_path: Path, lender: tuple[Lender, str]
) -> None:
    state, base = lender
    body = _audio(4_000_003)
    state.files[SID] = body
    window = _RecordingWindow()
    root = bt.booth_root(tmp_path)
    peer = lambda: (f"{base}/api/v1/b2b/usb/export/tracks/{SID}/audio", {})  # noqa: E731
    audio = cache.ensure_ranged_audio(
        root,
        LENDER_ID,
        SID,
        peer=peer,
        sha256=hashlib.sha256(body).hexdigest(),
        size_bytes=len(body),
        max_bytes=10**9,
        control=cache.FetchControl(streams=16, window=window),
    )
    assert audio.path.read_bytes() == body
    assert 0 < window.peak <= max(window.window, window.chunk_bytes(16)), window.peak
    assert window.outstanding == 0, "every granted byte is released"
    assert len([r for r in state.requests if "/audio" in r]) > 16, "requests are sub-ranges of a window chunk"
