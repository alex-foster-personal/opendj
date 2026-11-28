"""The set recorder's "Master mix (internal)" capture (SET-12).

Every other DJ app records its own master bus: what the audience hears, after
the master fader, before the hardware output, never the headphone cue. Open DJ
mixes in the page (Web Audio), so the page taps its master bus with an
AudioWorklet and streams 16-bit PCM here in sequenced chunks; this module
writes them as the same rolling WAV segments ``odj-audio record`` writes
(``audio_<UTC start>.wav``, 5 minutes each, every file created new, header
sizes rewritten after each chunk so a killed daemon leaves a playable file).
No loopback driver and no input device are involved.

Wire contract, one chunk per ``POST /api/sets/recorder/{id}/master-pcm``:

  * body: interleaved little-endian int16 stereo frames;
  * ``stream``: an id the page picks per tap. A new stream starts a new
    segment, because a new tap follows a gap (the page reloaded, or the audio
    graph was rebuilt on a device change) and segment names carry start times;
  * ``seq``: 0, 1, 2... within a stream. Anything else is a lost chunk and is
    refused, never written around;
  * ``sample_rate``: the page's AudioContext rate. A change starts a new
    segment, since a WAV file holds one rate.

The capture is ``starting`` until the first chunk, ``recording`` while chunks
arrive, and ``failed`` (with the reason) when none arrived within
:data:`ATTACH_TIMEOUT_S` of the start or for :data:`STALL_TIMEOUT_S` since the
last one: the page that was recording closed, or its engine stopped.

Every accepted chunk also feeds a :class:`LevelAccumulator` (issue #10371):
peak dBFS (session maximum and a rolling :data:`RECENT_PEAK_WINDOW_S` value in
audio time), full-scale samples, and clip events (runs of 3 or more frames with
a full-scale sample), mimicking the clip indicator of every DJ recorder.
"""

from __future__ import annotations

import array
import math
import struct
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO

from apps.shared.ffmpeg import resolve_ffmpeg

from .capture_types import CaptureStateName
from .recording_quality import SegmentFormat

#: The manifest / sets-DB ``capture_device`` of a master-mix recording.
MASTER_MIX_DEVICE_LABEL = "Open DJ master mix (internal)"
CHANNELS = 2
SAMPLE_WIDTH_BYTES = 2
FRAME_BYTES = CHANNELS * SAMPLE_WIDTH_BYTES
#: Same roll as odj-audio's capture and ffmpeg's segmenter.
SEGMENT_SECONDS = 300
#: The page has this long after the start to deliver its first chunk: it
#: loads the worklet module and waits for its first half-second of audio.
ATTACH_TIMEOUT_S = 10.0
#: Chunks arrive every 0.5 s; this many seconds without one is a dead tap.
STALL_TIMEOUT_S = 5.0
#: A chunk is at most a few seconds of audio; anything bigger is a bug.
MAX_CHUNK_BYTES = 4 * 1024 * 1024
MIN_SAMPLE_RATE = 8_000
MAX_SAMPLE_RATE = 192_000
_HEADER_BYTES = 44
#: The rolling ``peak_dbfs_recent`` window, in seconds of accepted audio.
RECENT_PEAK_WINDOW_S = 3.0
#: Full-scale int16 values; either one is a clipped sample.
_FULL_SCALE = (32767, -32768)
#: A clip event is a run of at least this many consecutive clipped frames.
CLIP_EVENT_MIN_FRAMES = 3
#: dBFS of one LSB: digital silence reads this, so the value stays finite.
SILENCE_FLOOR_DBFS = round(20 * math.log10(1 / 32768), 2)


#: Given ``(pcm, sample_rate)`` for each ACCEPTED chunk, after its WAV write
#: and outside the writer lock. A tee must not block and must not raise: it
#: runs on the master-pcm route's request path (STREAM-11486).
MasterMixTee = Callable[[bytes, int], None]


class MasterMixChunkRefused(ValueError):
    """A chunk that cannot be written where it claims to belong."""


class MasterMixRecordingStopped(MasterMixChunkRefused):
    """A chunk that arrived after its recording was cleanly stopped.

    Expected once at most per stop (the page's last chunk was in flight), so
    the route answers 410 and the page drops it quietly. A chunk out of order
    DURING a recording stays :class:`MasterMixChunkRefused` (409, loud).
    """


def _wav_header(sample_rate: int, data_bytes: int) -> bytes:
    byte_rate = sample_rate * FRAME_BYTES
    return (
        b"RIFF"
        + struct.pack("<I", 36 + data_bytes)
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, CHANNELS, sample_rate, byte_rate, FRAME_BYTES, 16)
        + b"data"
        + struct.pack("<I", data_bytes)
    )


def _dbfs(peak_abs: int) -> float:
    return round(20 * math.log10(max(peak_abs, 1) / 32768), 2)


class LevelAccumulator:
    """Peak and clip accounting over int16 stereo chunks; no numpy."""

    def __init__(self) -> None:
        self.peak_abs: int | None = None
        self.clipped_samples = 0
        self.clip_events = 0
        self._run_frames = 0
        self._audio_s = 0.0
        self._recent: deque[tuple[float, int]] = deque()

    def add(self, pcm: bytes, sample_rate: int) -> None:
        samples = array.array("h")
        samples.frombytes(pcm)
        if sys.byteorder == "big":
            samples.byteswap()
        hi, lo = max(samples), min(samples)
        chunk_peak = max(hi, -lo)
        n_clip = samples.count(_FULL_SCALE[0]) + samples.count(_FULL_SCALE[1])
        if n_clip or self._run_frames:
            self._scan_runs(samples)
        self.clipped_samples += n_clip
        self.peak_abs = chunk_peak if self.peak_abs is None else max(self.peak_abs, chunk_peak)
        self._audio_s += len(pcm) // FRAME_BYTES / sample_rate
        self._recent.append((self._audio_s, chunk_peak))
        while self._recent[0][0] <= self._audio_s - RECENT_PEAK_WINDOW_S:
            self._recent.popleft()

    def _scan_runs(self, samples: array.array[int]) -> None:
        run = self._run_frames
        events = 0
        for left, right in zip(samples[0::2], samples[1::2], strict=True):
            if left in _FULL_SCALE or right in _FULL_SCALE:
                run += 1
                if run == CLIP_EVENT_MIN_FRAMES:
                    events += 1
            else:
                run = 0
        self._run_frames = run
        self.clip_events += events

    def new_stream(self) -> None:
        """A new stream follows a gap, so an open clip run ends there."""
        self._run_frames = 0

    def snapshot(self) -> dict[str, float | int | None]:
        recent = max((p for _, p in self._recent), default=None)
        return {
            "peak_dbfs": None if self.peak_abs is None else _dbfs(self.peak_abs),
            "peak_dbfs_recent": None if recent is None else _dbfs(recent),
            "clipped_samples": self.clipped_samples,
            "clip_events": self.clip_events,
        }


class _Segment:
    """One open WAV file; created new, never replacing anything."""

    def __init__(self, path: Path, sample_rate: int) -> None:
        self.path = path
        self.sample_rate = sample_rate
        self.data_bytes = 0
        self._fh: BinaryIO = path.open("xb")
        self._fh.write(_wav_header(sample_rate, 0))

    @property
    def frames(self) -> int:
        return self.data_bytes // FRAME_BYTES

    def append(self, pcm: bytes) -> None:
        self._fh.seek(0, 2)
        self._fh.write(pcm)
        self.data_bytes += len(pcm)
        self._fh.seek(0)
        self._fh.write(_wav_header(self.sample_rate, self.data_bytes))
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()


#: The data size a streaming WAV header states: "until the pipe closes".
_STREAMING_WAV_DATA_BYTES = 0xFFFFFFFF - 36


#: ffmpeg output arguments per encoded segment format. ADTS is a stream of
#: self-framed AAC frames with no index, so like FLAC a killed daemon leaves a
#: file that decodes up to its last whole frame.
_ENCODE_ARGS: dict[str, list[str]] = {
    "flac": ["-c:a", "flac", "-f", "flac"],
    "aac": ["-c:a", "aac", "-f", "adts"],
}


class _EncodedSegment:
    """One FLAC or AAC file encoded live by ffmpeg from the PCM piped to it.

    ffmpeg writes frames as they fill, so a killed daemon leaves a file
    that decodes up to its last whole frame. ``-n`` refuses an existing name,
    so nothing is ever replaced.
    """

    def __init__(self, path: Path, sample_rate: int, ffmpeg: str, encode_args: list[str]) -> None:
        if path.exists():
            raise FileExistsError(path)
        self.path = path
        self.sample_rate = sample_rate
        self.data_bytes = 0
        # The bundled LGPL build has the wav demuxer but no raw s16le one, so
        # the pipe carries a streaming WAV: a header whose data size is unknown.
        argv = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-f", "wav", "-i", "pipe:0"]
        argv += [*encode_args, str(path)]
        self._proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        assert self._proc.stdin is not None
        self._proc.stdin.write(_wav_header(sample_rate, _STREAMING_WAV_DATA_BYTES))

    @property
    def frames(self) -> int:
        return self.data_bytes // FRAME_BYTES

    def _failure(self) -> str:
        err = self._proc.stderr.read().decode(errors="replace").strip() if self._proc.stderr else ""
        return f"the {self.path.suffix[1:].upper()} encoder for {self.path.name} exited with {self._proc.returncode}: {err or 'no message'}"

    def append(self, pcm: bytes) -> None:
        assert self._proc.stdin is not None
        if self._proc.poll() is not None:
            raise MasterMixChunkRefused(self._failure())
        try:
            self._proc.stdin.write(pcm)
            self._proc.stdin.flush()
        except BrokenPipeError as exc:
            self._proc.wait()
            raise MasterMixChunkRefused(self._failure()) from exc
        self.data_bytes += len(pcm)

    def close(self) -> None:
        assert self._proc.stdin is not None
        self._proc.stdin.close()
        if self._proc.wait(timeout=30) != 0:
            raise MasterMixChunkRefused(self._failure())


class MasterMixWriter:
    """Writes the page's master-mix chunks for one recording session."""

    def __init__(
        self,
        session_dir: Path,
        *,
        segment_seconds: int | None = None,
        segment_format: SegmentFormat = "wav",
        bitrate_kbps: int | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.session_dir = Path(session_dir)
        # Read at construction, not def time, so a test can shorten the roll.
        self.segment_seconds = SEGMENT_SECONDS if segment_seconds is None else segment_seconds
        self.segment_format: SegmentFormat = segment_format
        # Resolved at the start, so a missing encoder fails the start, not a chunk.
        self._ffmpeg = resolve_ffmpeg() if segment_format in _ENCODE_ARGS else None
        self._encode_args = [*_ENCODE_ARGS.get(segment_format, [])]
        if segment_format == "aac":
            if bitrate_kbps is None:
                raise ValueError("an aac master mix needs bitrate_kbps")
            self._encode_args[2:2] = ["-b:a", f"{bitrate_kbps}k"]
        self._monotonic = monotonic
        self._utc_now = utc_now
        self._lock = threading.Lock()
        self._started_at = monotonic()
        self._last_chunk_at: float | None = None
        # When the first accepted frame was captured: arrival minus its own
        # duration (the page posts a chunk once it is full), server clock.
        self._first_frame_at: float | None = None
        self._attached_at: float | None = None
        self._stream: str | None = None
        self._next_seq = 0
        self._segment: _Segment | _EncodedSegment | None = None
        self._closed = False
        self._terminal_attach_error: str | None = None
        self._tees: list[MasterMixTee] = []
        self._segment_paths: list[Path] = []
        # What the page SENT and this writer accepted, counted from the request
        # bodies, independently of what reached disk: the two must match exactly.
        self.chunks_accepted = 0
        self.frames_accepted = 0
        self.streams = 0
        self._levels = LevelAccumulator()

    # -- capture-handle surface (what Recorder.capture_state reads) --------

    def current_state(self) -> CaptureStateName:
        return self._state_and_error()[0]

    @property
    def error(self) -> str | None:
        return self._state_and_error()[1]

    def mark_attach_failed(self, reason: str) -> None:
        """Record why master tap attach failed before any audio arrives (SETREC-23)."""
        with self._lock:
            self._terminal_attach_error = reason

    def attach_failure_reason(self) -> str | None:
        with self._lock:
            return self._terminal_attach_error

    def _state_and_error(self) -> tuple[CaptureStateName, str | None]:
        with self._lock:
            if self._terminal_attach_error is not None:
                return "failed", self._terminal_attach_error
            if self._closed:
                return "stopped", None
            now = self._monotonic()
            if self._last_chunk_at is None:
                if now - self._started_at > ATTACH_TIMEOUT_S:
                    return "failed", (
                        f"no master-mix audio arrived within {ATTACH_TIMEOUT_S:.0f} s of the "
                        "start: the master mix is recorded by an open /performance page "
                        "playing through the Web Audio engine"
                    )
                return "starting", None
            if now - self._last_chunk_at > STALL_TIMEOUT_S:
                return "failed", (
                    f"no master-mix audio for {now - self._last_chunk_at:.0f} s: the page "
                    "recording the master mix closed or its audio engine stopped"
                )
            return "recording", None

    # -- writing -----------------------------------------------------------

    def append(self, *, stream: str, seq: int, sample_rate: int, pcm: bytes) -> None:
        """Write one chunk, or refuse it with :class:`MasterMixChunkRefused`."""
        if not MIN_SAMPLE_RATE <= sample_rate <= MAX_SAMPLE_RATE:
            raise MasterMixChunkRefused(f"sample_rate {sample_rate} is outside 8000..192000")
        if not pcm or len(pcm) % FRAME_BYTES:
            raise MasterMixChunkRefused(
                f"a chunk is whole stereo int16 frames ({FRAME_BYTES} bytes each); got {len(pcm)} bytes"
            )
        if len(pcm) > MAX_CHUNK_BYTES:
            raise MasterMixChunkRefused(f"a {len(pcm)}-byte chunk exceeds {MAX_CHUNK_BYTES}")
        with self._lock:
            if self._closed:
                raise MasterMixRecordingStopped("the recording has stopped")
            if stream != self._stream:
                if seq != 0:
                    raise MasterMixChunkRefused(f"stream {stream!r} must start at seq 0, not {seq}")
                self._stream = stream
                self.streams += 1
                self._next_seq = 0
                self._levels.new_stream()
                self._close_segment()
            if seq != self._next_seq:
                raise MasterMixChunkRefused(
                    f"chunk {seq} of stream {stream!r} arrived where {self._next_seq} was "
                    "expected: a chunk was lost, so the recording would have a hole"
                )
            segment = self._segment
            if (
                segment is None
                or segment.sample_rate != sample_rate
                or segment.frames >= self.segment_seconds * segment.sample_rate
            ):
                self._close_segment()
                segment = self._segment = self._open_segment(sample_rate)
                self._segment_paths.append(segment.path)
            segment.append(pcm)
            self._next_seq += 1
            self._last_chunk_at = self._monotonic()
            if self._first_frame_at is None:
                self._first_frame_at = self._last_chunk_at - len(pcm) / FRAME_BYTES / sample_rate
            self.chunks_accepted += 1
            self.frames_accepted += len(pcm) // FRAME_BYTES
            self._levels.add(pcm, sample_rate)
            tees = tuple(self._tees)
        for tee in tees:
            tee(pcm, sample_rate)

    def add_tee(self, tee: MasterMixTee) -> None:
        """Hand every later accepted chunk to ``tee`` too; the WAV is unchanged."""
        with self._lock:
            self._tees.append(tee)

    def remove_tee(self, tee: MasterMixTee) -> None:
        """Stop handing chunks to ``tee``; ValueError if it was never added."""
        with self._lock:
            self._tees.remove(tee)

    def recorded_bytes(self) -> int:
        """Bytes on disk across every segment this writer created, so far."""
        with self._lock:
            return sum(p.stat().st_size for p in self._segment_paths if p.exists())

    @property
    def sample_rate(self) -> int | None:
        """The open segment's rate, or None before the first chunk."""
        with self._lock:
            return None if self._segment is None else self._segment.sample_rate

    def _open_segment(self, sample_rate: int) -> _Segment | _EncodedSegment:
        """A new ``audio_<UTC start>.<format>``; a taken second moves to the next one."""
        self.session_dir.mkdir(parents=True, exist_ok=True)
        start = self._utc_now().replace(microsecond=0)
        for _ in range(60):
            path = self.session_dir / f"audio_{start.strftime('%Y-%m-%dT%H-%M-%S')}.{self.segment_format}"
            try:
                if self._ffmpeg is not None:
                    return _EncodedSegment(path, sample_rate, self._ffmpeg, self._encode_args)
                return _Segment(path, sample_rate)
            except FileExistsError:
                start += timedelta(seconds=1)
        raise MasterMixChunkRefused(f"no free segment name in {self.session_dir} near {start}")

    def _close_segment(self) -> None:
        if self._segment is not None:
            self._segment.close()
            self._segment = None

    def mark_tap_attached(self) -> None:
        """The start route saw the page connect its tap (SET-12); splits the
        start gap into the push round trip and the tap's own first audio."""
        with self._lock:
            if self._attached_at is None:
                self._attached_at = self._monotonic()

    def _ms_since_start(self, at: float | None) -> int | None:
        return None if at is None else round((at - self._started_at) * 1000)

    def start_to_first_frame_ms(self) -> int | None:
        """Server-clock ms from the recording's start to its first captured
        frame (SET-12: under about 100 ms once a page is attached on start)."""
        if self._first_frame_at is None:
            return None
        return self._ms_since_start(self._first_frame_at)

    def levels(self) -> dict[str, float | int | None]:
        """Peak and clip counters so far (issue #10371); still valid after close."""
        with self._lock:
            return self._levels.snapshot()

    def summary(self) -> dict[str, float | int | None]:
        """What was accepted, for the ``master_mix_closed`` timeline event: the
        frame total must equal the WAV frames on disk across every segment."""
        with self._lock:
            return {
                "frames_accepted": self.frames_accepted,
                "chunks_accepted": self.chunks_accepted,
                "streams": self.streams,
                "start_to_first_frame_ms": self.start_to_first_frame_ms(),
                "start_to_tap_attached_ms": self._ms_since_start(self._attached_at),
                **self._levels.snapshot(),
            }

    def close(self) -> None:
        """Close the open segment; later chunks are refused."""
        with self._lock:
            self._close_segment()
            self._closed = True


__all__ = [
    "ATTACH_TIMEOUT_S",
    "CLIP_EVENT_MIN_FRAMES",
    "MASTER_MIX_DEVICE_LABEL",
    "MAX_CHUNK_BYTES",
    "RECENT_PEAK_WINDOW_S",
    "SILENCE_FLOOR_DBFS",
    "STALL_TIMEOUT_S",
    "LevelAccumulator",
    "MasterMixChunkRefused",
    "MasterMixRecordingStopped",
    "MasterMixTee",
    "MasterMixWriter",
]
