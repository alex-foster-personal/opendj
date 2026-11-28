"""Recorder config and live recorder implementation."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import paths as sets_paths
from .capture import (
    CAPTURE_STARTUP_CHECK_S,
    DEFAULT_DEVICE_NAME,
    CaptureBackend,
    CaptureHandle,
    start_capture,
)
from .control_events import (
    ControlsJsonl,
    RawControlStamp,
    assign_session,
    coalesce_continuous,
)
from .manifest import AudioSegment
from .master_mix import MasterMixWriter
from .record_session import DEFAULT_HEARTBEAT_INTERVAL_S, DEFAULT_POLL_INTERVAL_S
from .record_timeline import TimelineJsonl
from .recording_quality import SegmentFormat
from .state import Event, SetsState

logger = logging.getLogger(__name__)


@dataclass
class RecorderConfig:
    """Knobs for the recorder. Sensible defaults match the plan spec."""

    sources: tuple[str, ...] = ("djay_monitor",)
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S
    heartbeat_interval_s: float = DEFAULT_HEARTBEAT_INTERVAL_S
    capture_device_name: str = DEFAULT_DEVICE_NAME
    ffmpeg_device_idx: int | None = None
    # The input's exact name when REC picked it by name: odj-audio opens it
    # by that name rather than by an index that can move (SET-11).
    capture_input_name: str | None = None
    # The backend REC resolved at start; None lets start_capture pick (SET-11).
    capture_backend: CaptureBackend | None = None
    # SET-12: record the page's own master bus, streamed over HTTP, instead
    # of an input device. No capture process runs.
    master_mix: bool = False
    # The master mix's segment format, from the recording quality setting.
    master_mix_format: SegmentFormat = "wav"
    # The nominal bitrate when that format is lossy (aac); None otherwise.
    master_mix_bitrate_kbps: int | None = None
    # When True we skip the ffmpeg subprocess entirely (test mode).
    capture_disabled: bool = False
    djay_db_path: Path | None = None
    rb_db_path: Path | None = None


@dataclass
class Recorder:
    """Live set recorder. One instance per active session.

    The object is thread-safe; the main thread drives ``start`` / ``stop``
    / ``run_poll_iteration`` (test hook). Source threads call
    ``state.record_event`` which is itself thread-safe.
    """

    session_id: str
    session_dir: Path
    config: RecorderConfig
    state: SetsState
    timeline: TimelineJsonl
    controls: ControlsJsonl
    session_started_at: datetime
    _control_seq: int = 0
    _sources: dict[str, Any] = field(default_factory=dict)
    _capture: CaptureHandle | None = None
    _master: MasterMixWriter | None = None
    _terminal_capture_error: str | None = None
    _poll_threads: list[threading.Thread] = field(default_factory=list)
    _heartbeat_thread: threading.Thread | None = None
    _stop_event: threading.Event = field(default_factory=threading.Event)

    # ------------------------------------------------------------------
    # event helpers
    # ------------------------------------------------------------------

    def _rel_ts(self) -> float:
        delta = datetime.now(UTC) - self.session_started_at
        return max(0.0, delta.total_seconds())

    def _emit(self, event: Event) -> None:
        self.state.record_event(event)
        self.timeline.append(event)

    def _wall(self) -> str:
        return datetime.now(UTC).isoformat(timespec="milliseconds")

    def _emit_simple(self, action: str, value: dict[str, Any] | None = None) -> None:
        self._emit(
            Event(
                session_id=self.session_id,
                timestamp_s=self._rel_ts(),
                wall_clock=self._wall(),
                action=action,
                source="recorder",
                value=value or {},
            )
        )

    def drain_control_stamps(self, stamps: list[RawControlStamp]) -> int:
        """Coalesce, validate, append ``controls.jsonl`` and mirror to sqlite."""
        if not stamps:
            return 0
        sample_rate = stamps[0].sample_rate
        merged = coalesce_continuous(stamps, sample_rate=sample_rate)
        events = assign_session(
            self.session_id,
            merged,
            start_seq=self._control_seq,
            wall_clock=self._wall,
        )
        for event in events:
            self.controls.append(event)
            self.state.record_control_event(event.to_dict())
        self._control_seq += len(events)
        return len(events)

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    def start_capture(
        self,
        *,
        start_capture_fn: Callable[..., CaptureHandle] = start_capture,
    ) -> None:
        """Spawn ffmpeg unless the config disables capture."""
        if self.config.capture_disabled:
            return
        if self.config.master_mix:
            # SET-12: the page streams the master bus in; nothing to spawn.
            self._master = MasterMixWriter(
                self.session_dir,
                segment_format=self.config.master_mix_format,
                bitrate_kbps=self.config.master_mix_bitrate_kbps,
            )
            return
        if self.config.ffmpeg_device_idx is None:
            logger.warning("capture enabled but no ffmpeg_device_idx; skipping ffmpeg")
            return
        self._capture = start_capture_fn(
            self.session_dir,
            self.config.ffmpeg_device_idx,
            startup_check_s=CAPTURE_STARTUP_CHECK_S,
            device_name=self.config.capture_input_name,
            backend=self.config.capture_backend,
        )

    def capture_state(self) -> str:
        """``none`` without audio capture, else the capture's own state."""
        if self._terminal_capture_error is not None:
            return "failed"
        if self._master is not None:
            return self._master.current_state()
        if self._capture is None:
            return "none"
        return self._capture.current_state()

    def note_master_attach_failure(self, reason: str) -> None:
        """Persist a terminal attach failure before stop (SETREC-23)."""
        if self._master is not None:
            self._master.mark_attach_failed(reason)

    def capture_error(self) -> str | None:
        """Why the capture failed, as the engine said it, when it failed and said."""
        if self._terminal_capture_error is not None:
            return self._terminal_capture_error
        if self._master is not None:
            return self._master.error
        if self._capture is None or self._capture.current_state() != "failed":
            return None
        return self._capture.state.error

    def _close_master_capture(self) -> None:
        """Freeze accepted frames and retain an empty capture's terminal failure."""
        if self._master is not None:
            # PCM appends run outside the service lock. close() serializes
            # with them and is safe for shutdown() to repeat.
            self._master.close()
            if self._master.frames_accepted == 0:
                self._terminal_capture_error = "master recording stopped before any audio frames were captured"

    def attach_source(self, name: str, source_obj: Any) -> None:
        """Register a deck-state source that exposes ``poll_once()``."""
        if not hasattr(source_obj, "poll_once"):
            raise TypeError(f"source {name!r} must expose poll_once()")
        self._sources[name] = source_obj

    def run_poll_iteration(self) -> None:
        """Poll every registered source once (for deterministic tests)."""
        for name, source in self._sources.items():
            try:
                source.poll_once()
            except Exception as exc:  # pragma: no cover -- defensive
                logger.exception("source %s poll raised", name)
                self._emit_simple(
                    "source_error",
                    {"source": name, "kind": type(exc).__name__, "detail": str(exc)},
                )

    def _poll_loop(self, name: str, source: Any) -> None:
        while not self._stop_event.is_set():
            try:
                source.poll_once()
            except Exception as exc:  # pragma: no cover -- defensive
                logger.exception("source %s poll raised", name)
                self._emit_simple(
                    "source_error",
                    {"source": name, "kind": type(exc).__name__, "detail": str(exc)},
                )
            self._stop_event.wait(self.config.poll_interval_s)

    def _heartbeat_loop(self) -> None:
        while not self._stop_event.is_set():
            self._emit_simple("heartbeat")
            self._stop_event.wait(self.config.heartbeat_interval_s)

    def start_threads(self) -> None:
        """Kick off source-polling + heartbeat threads."""
        for name, source in self._sources.items():
            t = threading.Thread(
                target=self._poll_loop,
                args=(name, source),
                name=f"sets-source-{name}",
                daemon=True,
            )
            t.start()
            self._poll_threads.append(t)
        hb = threading.Thread(
            target=self._heartbeat_loop,
            name="sets-heartbeat",
            daemon=True,
        )
        hb.start()
        self._heartbeat_thread = hb

    def shutdown(
        self,
        *,
        stop_capture_fn: Callable[[CaptureHandle], int] | None = None,
    ) -> None:
        """Stop threads + ffmpeg; write the closing session_end event."""
        self._stop_event.set()
        for t in self._poll_threads:
            t.join(timeout=2.0)
        if self._heartbeat_thread is not None:
            self._heartbeat_thread.join(timeout=2.0)
        if self._master is not None:
            attach_reason = self._master.attach_failure_reason()
            mix_summary = self._master.summary()
            zero_frames = mix_summary.get("frames_accepted") == 0
            self._master.close()
            if attach_reason and zero_frames:
                self._emit_simple(
                    "master_tap_failed",
                    {"reason": attach_reason, "phase": "attach"},
                )
            # SET-12: what the page sent and was accepted, so the WAV frames
            # on disk can be checked against it exactly (no pad, no dupes).
            self._emit_simple("master_mix_closed", mix_summary)
        if self._capture is not None and stop_capture_fn is not None:
            try:
                stop_capture_fn(self._capture)
            except Exception:  # pragma: no cover -- guard
                logger.exception("ffmpeg stop raised")

    # ------------------------------------------------------------------
    # segments
    # ------------------------------------------------------------------

    def list_segments(self) -> list[AudioSegment]:
        """Return one :class:`AudioSegment` per audio segment on disk.

        Duration is cached (None) here; a follow-up step (Plan 12-03
        audio helper) can ffprobe if we need precise values. For the
        manifest it's enough to have the size + wall-clock start.
        """
        out: list[AudioSegment] = []
        for seg_path in sets_paths.segment_files(self.session_dir):
            stat = seg_path.stat()
            start_t = _segment_start_from_name(seg_path.name, self.session_started_at)
            out.append(
                AudioSegment(
                    name=seg_path.name,
                    start_t_s=start_t,
                    duration_s=None,
                    size_bytes=stat.st_size,
                )
            )
        return out


def _segment_start_from_name(
    name: str,
    session_started_at: datetime,
) -> float:
    """Extract the audio_<iso>.(wav|mp3) UTC timestamp and return rel seconds."""
    stem = Path(name).stem
    prefix = "audio_"
    if not stem.startswith(prefix):
        return 0.0
    raw = stem[len(prefix) :]
    try:
        dt = datetime.strptime(raw, "%Y-%m-%dT%H-%M-%S").replace(tzinfo=UTC)
    except ValueError:
        return 0.0
    return max(0.0, (dt - session_started_at).total_seconds())
