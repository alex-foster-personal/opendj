"""Booth transfer configuration and cache path helpers."""

from __future__ import annotations

from pathlib import Path

from . import peer_usb_cache as cache


class CFG:
    #: Range streams per track, and for files over ``LARGE_FILE_BYTES`` (S3R: 94.2% -> 100%
    #: verified within 10 s at 1% loss / 25 ms one-way; every N=16 miss was a 42-60 MB file).
    STREAMS: int = 16
    STREAMS_LARGE: int = 32
    LARGE_FILE_BYTES: int = 32 * 1024**2
    CACHE_RELPATH: Path = Path("state") / "booth-cache"
    #: Booth cache cap: a long set of lossless tracks, all deleted after the set anyway.
    CACHE_MAX_BYTES: int = 8 * 1024**3
    #: Whole-transfer deadline for one track (a resume picks up the kept ranges).
    DEADLINE_S: float = 300.0
    #: The lender applies the same commit a moment after us; its 404 is retried this long
    #: before the track reads "not found" (its lend is not in place yet).
    GRANT_RACE_S: float = 3.0
    GRANT_RETRY_S: float = 0.1
    #: How long ``close`` waits for an in-flight transfer to stop before deleting under it.
    STOP_WAIT_S: float = 10.0
    # ---- pacing (B2BBOOTH-44): chosen from the rig data in private-path-redacted
    PACING_ENABLED: bool = True
    #: Token-free door route answered by the door itself (no engine hop): a clean round trip.
    PROBE_PATH: str = "/b2b-pair/hello"
    PROBE_ACTIVE_HZ: float = 10.0
    PROBE_IDLE_HZ: float = 1.0
    PROBE_TIMEOUT_S: float = 2.0
    #: Queueing delay the transfer may add to the round trip (the control bar is one RTT +
    #: 50 ms). Rig rounds 7-8 (door round trip instrument): 30 ms met the 10 s gate in every run
    #: at 1% / 25 ms; 10 ms and a 768 KiB window cap broke it. Rounds 10-11 (the booth control
    #: lane through the engine, one way, 0.1% / 5 ms, bar 64 ms): p95 89 ms at 30, 75 at 20, 64 at
    #: 15, while the 10 s share at 1% / 25 ms fell 99.2% -> 98.3% -> 95.0%. 15 is the only value
    #: that met both bars on the rig, both by a thin margin (private-path-redacted).
    TARGET_QDELAY_MS: float = 15.0
    #: Bytes requested and not yet received, across every range stream of every transfer
    #: (an application-level receive window, the rLEDBAT idea, RFC 9840): the sender can
    #: never put more than this on the link, so the queue it can build is bounded by it.
    WINDOW_START_BYTES: int = 512 * 1024
    WINDOW_MIN_BYTES: int = 64 * 1024
    WINDOW_MAX_BYTES: int = 64 * 1024**2
    #: One range request asks for window / streams bytes, within these bounds. Each request
    #: costs one round trip of idle stream, so a chunk is never tiny (rig round 2: 32 KiB
    #: chunks halved goodput at 25 ms one-way), and never so big that a window of a few MB
    #: keeps most of 32 streams idle (round 5: 128 KiB).
    CHUNK_MIN_BYTES: int = 64 * 1024
    CHUNK_MAX_BYTES: int = 1024**2
    #: Per probe sample: window *= 1 - gain * over (over the target) or 1 + gain * under.
    #: (A slow-start gain of 0.5 until the first cut was measured in rounds 6-7: no faster
    #: to ready, a worse control-lane tail; removed.)
    DECREASE_GAIN: float = 0.3
    INCREASE_GAIN: float = 0.15
    #: Base round trip = minimum over this many one-minute buckets (LEDBAT's base history).
    BASE_HISTORY_MIN: int = 10
    #: The delay the controller acts on is the minimum of the last few samples (LEDBAT's noise
    #: filter): one probe that waited out a TCP retransmit is loss, not a queue (rig round 4:
    #: cutting on single spikes at 1% loss held the window at its start); a queue persists.
    DELAY_FILTER: int = 2
    #: Congestion window validation (RFC 7661): the window grows only when the streams had at
    #: least this share of it outstanding since the last sample, so a loss-limited transfer
    #: that cannot fill it never inflates it into a flood for the first loss-free moment.
    VALIDATION_SHARE: float = 0.9
    #: Delivered bytes/s is reported over this window (status only).
    DELIVERY_WINDOW_S: float = 1.0
    #: A blocked grant re-checks its cancel this often.
    WAIT_SLICE_S: float = 0.25


def streams_for(size: int) -> int:
    """Range streams for a file of ``size`` bytes: 16, or 32 above 32 MB (S3R)."""
    if size <= 0:
        raise ValueError(f"size must be positive, got {size}")
    return CFG.STREAMS_LARGE if size > CFG.LARGE_FILE_BYTES else CFG.STREAMS


def booth_root(data_dir: Path) -> Path:
    return data_dir / CFG.CACHE_RELPATH


def booth_entry(data_dir: Path, lender_id: str, stable_id: str) -> Path | None:
    """The booth cache entry for a borrower id's parts when the booth received (or is
    receiving) that track, else None (the borrowed-USB cache serves it)."""
    root = booth_root(data_dir)
    entry = cache.entry_dir(root, lender_id, stable_id)
    return entry if (entry / "track.json").is_file() else None
