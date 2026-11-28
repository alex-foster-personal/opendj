"""Server-owned lifecycle for the Sets recorder.

HTTP start/stop must retain the exact :class:`Recorder` instance because only
that object can settle its poll threads and ffmpeg process safely.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
import wave
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from apps.shared.process_liveness import pid_is_alive
from apps.stream.encoder import MasterMixEncoder, require_master_source
from apps.stream.service import StreamService

from . import capture as capture_mod
from . import disk_estimate, recording_quality
from . import paths as sets_paths
from . import record as record_mod
from .control_events import RawControlStamp
from .master_mix import FRAME_BYTES, MASTER_MIX_DEVICE_LABEL, MasterMixRecordingStopped
from .state import SetsState

#: Manifest/DB capture_device for a session started without audio (SET-10).
NO_AUDIO_DEVICE_LABEL = "none (tracklist only)"
#: The last input REC started on, kept by the daemon under the sets root. Not
#: browser storage: the desktop shell serves the UI from a loopback port the OS
#: assigns per launch, and web storage is scoped to that port (SET-10).
REMEMBERED_INPUT_FILENAME = "recorder-input.json"
#: SETREC-15677: the recording the daemon closed at shutdown, kept until the
#: owner answers "Continue recording from where you were?". While it exists no
#: REC starts, so a restart never writes audio by itself.
INTERRUPTED_FILENAME = "recorder-interrupted.json"
#: SETREC-15677: whether the first deck play starts REC (SETREC-11802b).
AUTO_START_FILENAME = "recorder-auto-start.json"
ContinueAnswer = Literal["continue", "stop"]

#: What a recording records (SET-12): ``master`` the app's own master bus,
#: streamed in by the page; ``loopback`` a loopback input (BlackHole);
#: ``external`` any other input (an audio interface carrying a hardware
#: mixer's output back in); ``none`` the tracklist only.
RecordSource = Literal["master", "loopback", "external", "none"]
RECORD_SOURCES: tuple[RecordSource, ...] = ("master", "loopback", "external", "none")
_DEVICE_SOURCES: frozenset[str] = frozenset({"loopback", "external"})
#: Late chunks one stopped recording may get before the server says so at
#: INFO (SET-12): the normal case is ONE (the chunk in flight at the stop).
LATE_CHUNK_CANARY = 2

_log = logging.getLogger(__name__)
#: Status level fields when this process records no master-mix audio (#10371).
_NO_LEVELS: dict[str, Any] = {
    "peak_dbfs": None,
    "peak_dbfs_recent": None,
    "clipped_samples": None,
    "clip_events": None,
    "elapsed_s": None,
    "audio_bytes": None,
    "recorded_bytes": None,
    "write_rate_bytes_s": None,
    "disk_free_bytes": None,
    "disk_minutes_left": None,
}


class RecorderConflict(RuntimeError):
    """Raised when a command conflicts with the owned recorder lifecycle."""


class RememberedInputUnreadable(RuntimeError):
    """Raised when the remembered REC input file exists but is not usable."""


class RecorderRequestInvalid(ValueError):
    """A start that names its source and its input inconsistently (SET-12)."""


class RecorderStartFailed(RuntimeError):
    """Raised when REC start cannot complete and the attempt was torn down."""


class RecorderService:
    """Own one live recorder from start through stop or daemon shutdown."""

    def __init__(
        self,
        *,
        sets_root: Path | None = None,
        db_path: Path | None = None,
        capture_enabled: bool = True,
        list_devices: Callable[[], list[capture_mod.InputDevice]] = capture_mod.list_input_devices,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        self.sets_root = Path(sets_root or sets_paths.SETS_DIR)
        self.db_path = Path(db_path or sets_paths.SETS_DB)
        self.capture_enabled = capture_enabled
        self.list_devices = list_devices
        # The process environment the capture backend is chosen from
        # (``ODJ_AUDIO_BIN``); None reads this process's own.
        self.environ = environ
        self.remembered_input_path = self.sets_root / REMEMBERED_INPUT_FILENAME
        self.interrupted_path = self.sets_root / INTERRUPTED_FILENAME
        self.auto_start_path = self.sets_root / AUTO_START_FILENAME
        self._continue_pending: dict[str, Any] | None = self._read_interrupted()
        self._lock = threading.Lock()
        self._recorder: record_mod.Recorder | None = None
        self._source: RecordSource | None = None
        self._encoder: MasterMixEncoder | None = None
        self._stream = StreamService()
        self._stream_tee: Any = None
        # Recordings this daemon stopped cleanly, newest last, so a chunk the
        # page had in flight at the stop is told apart from a lost one (SET-12).
        self._cleanly_stopped: list[str] = []
        # Late chunks dropped per cleanly stopped recording: one is the normal
        # in-flight chunk; more is a page tap still streaming (the canary).
        self._late_chunks: dict[str, int] = {}
        # The owned recording's disk estimator, keyed by its session folder (#10366).
        self._disk: tuple[Path, disk_estimate.DiskEstimator] | None = None

    def _owned_levels(self, recorder: record_mod.Recorder) -> dict[str, Any]:
        """Elapsed time, master-mix bytes and level counters (issue #10371)."""
        disk = self._disk_fields(recorder)
        master = recorder._master
        if master is None:
            # A device source's segments are written by the capture backend; their size is the recording's.
            device_bytes = _segment_bytes(recorder.session_dir) if self._source in _DEVICE_SOURCES else None
            return {**_NO_LEVELS, "elapsed_s": round(recorder._rel_ts(), 3), "recorded_bytes": device_bytes, **disk}
        return {
            **master.levels(),
            "elapsed_s": round(recorder._rel_ts(), 3),
            "audio_bytes": master.frames_accepted * FRAME_BYTES,
            "recorded_bytes": master.recorded_bytes(),
            **disk,
        }

    def _disk_fields(self, recorder: record_mod.Recorder) -> dict[str, Any]:
        """Write rate, free space and minutes left from the session's segments on disk (#10366)."""
        session_dir = Path(recorder.session_dir)
        if self._disk is None or self._disk[0] != session_dir:
            # The estimator's path is the session folder, so free space is read on its parent, the sets root.
            estimator = disk_estimate.DiskEstimator(session_dir, clock=recorder._rel_ts, size_of=_segment_bytes)
            self._disk = (session_dir, estimator)
        estimate = self._disk[1].sample()
        return {
            "write_rate_bytes_s": estimate.write_rate_bytes_s,
            "disk_free_bytes": estimate.disk_free_bytes,
            "disk_minutes_left": estimate.disk_minutes_left,
        }

    def _idle_status(self) -> dict[str, Any]:
        return {
            "active": False,
            "session_id": None,
            "pid": None,
            "owned": False,
            "recoverable": False,
            "capture": "none",
            "capture_error": None,
            "capture_source": None,
            "recordings_dir": str(self.sets_root),
            "continue_pending": self._public_continue_pending(),
            **_NO_LEVELS,
        }

    def _owned_status(self, recorder: record_mod.Recorder) -> dict[str, Any]:
        return {
            "active": True,
            "session_id": recorder.session_id,
            "pid": os.getpid(),
            "owned": True,
            "recoverable": False,
            "capture": recorder.capture_state(),
            "capture_error": recorder.capture_error(),
            "capture_source": self._source,
            "recordings_dir": str(self.sets_root),
            "continue_pending": None,
            **self._owned_levels(recorder),
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            if self._recorder is not None:
                return self._owned_status(self._recorder)
            external = record_mod.status(
                sets_root=self.sets_root,
                state=SetsState(db_path=self.db_path),
            )
        if not external["active"]:
            return self._idle_status()
        return {
            "active": True,
            "session_id": external.get("session_id"),
            "pid": external.get("pid"),
            "owned": False,
            "recoverable": not _pid_is_running(int(external["pid"])),
            # Another process owns that recording; its capture is not visible here.
            "capture": "unknown",
            "capture_error": None,
            "capture_source": None,
            "recordings_dir": str(self.sets_root),
            "continue_pending": self._public_continue_pending(),
            **_NO_LEVELS,
        }

    def start(
        self,
        *,
        session_id: str | None,
        source: RecordSource,
        ffmpeg_device_idx: int | None = None,
        device_name: str | None = None,
        sources: tuple[str, ...],
    ) -> dict[str, Any]:
        """Start a recording of ``source``: the master mix, one input, or none.

        ``device_name`` is resolved to the backend's index HERE, at start: the
        index of a named input moves whenever another input is plugged in,
        so a remembered index records whatever now sits at it.
        """
        # Resolved BEFORE the lock: listing spawns ffmpeg (up to 10 s), and
        # status() shares the lock. A missing input or ffmpeg starts nothing.
        device_idx, device_label, backend = self._resolve_input(source, ffmpeg_device_idx, device_name)
        with self._lock:
            if self._recorder is not None:
                raise RecorderConflict(f"session {self._recorder.session_id} is already recording")
            if self._continue_pending is not None:
                raise RecorderConflict(
                    f"session {self._continue_pending['session_id']} was recording when Open DJ closed; "
                    "answer continue or stop first"
                )
            external = record_mod.status(
                sets_root=self.sets_root,
                state=SetsState(db_path=self.db_path),
            )
            if external["active"]:
                raise RecorderConflict(
                    f"session {external['session_id']} is owned by recorder process {external['pid']}"
                )

            state = SetsState(db_path=self.db_path)
            resolved_id = record_mod.resolve_session_id(
                session_id,
                root=self.sets_root,
            )
            master = source == "master"
            config = record_mod.RecorderConfig(
                sources=sources,
                capture_device_name=device_label,
                ffmpeg_device_idx=device_idx,
                capture_input_name=device_name,
                capture_backend=backend,
                master_mix=master,
                master_mix_format=(quality := recording_quality.read_quality(self.sets_root)).segment_format,
                master_mix_bitrate_kbps=quality.bitrate_kbps,
                # The master mix needs no capture process, so a daemon run
                # without device capture (tests, CI) still records it.
                capture_disabled=source == "none" or not (self.capture_enabled or master),
            )
            recorder: record_mod.Recorder | None = None
            try:
                recorder = record_mod.start(
                    session_id=resolved_id,
                    config=config,
                    sets_root=self.sets_root,
                    state=state,
                )
                recorder.start_threads()
            except Exception as startup_exc:
                cleanup_exc: BaseException | None = None
                try:
                    if recorder is not None:
                        record_mod.stop(recorder)
                    elif state.get_session(resolved_id):
                        record_mod.finalize(
                            resolved_id,
                            sets_root=self.sets_root,
                            state=state,
                        )
                except Exception as exc:  # noqa: BLE001 -- best-effort REC teardown may raise anything
                    cleanup_exc = exc
                if isinstance(
                    startup_exc,
                    (capture_mod.CaptureUnavailable, RecorderConflict, RecorderRequestInvalid),
                ):
                    raise
                if cleanup_exc is not None:
                    raise RecorderStartFailed(
                        f"REC start failed: {startup_exc}; cleanup failed: {cleanup_exc}"
                    ) from cleanup_exc
                raise RecorderStartFailed(f"REC start failed: {startup_exc}") from startup_exc
            self._recorder = recorder
            self._source = source
            if source in ("master", "none"):
                self._remember_input({"kind": source})
            elif device_name is not None:
                self._remember_input({"kind": "device", "name": device_name})
            return self._owned_status(recorder)

    def _resolve_input(
        self,
        source: RecordSource,
        ffmpeg_device_idx: int | None,
        device_name: str | None,
    ) -> tuple[int | None, str, capture_mod.CaptureBackend | None]:
        """(backend index or None, manifest label, the backend that will record
        it) for ``source``."""
        named = (ffmpeg_device_idx is not None) + (device_name is not None)
        if source not in RECORD_SOURCES:
            raise RecorderRequestInvalid(f"source {source!r} is not one of {RECORD_SOURCES}")
        if source in _DEVICE_SOURCES and named != 1:
            raise RecorderRequestInvalid(
                f"source {source!r} records one input: name exactly one of ffmpeg_device_idx or device_name"
            )
        if source not in _DEVICE_SOURCES and named != 0:
            raise RecorderRequestInvalid(f"source {source!r} records no input, so names none")
        if source == "none":
            return None, NO_AUDIO_DEVICE_LABEL, None
        if source == "master":
            return None, MASTER_MIX_DEVICE_LABEL, None
        backend = capture_mod.capture_backend(environ=self.environ) if self.capture_enabled else None
        if device_name is not None:
            return self._index_of(device_name, source), device_name, backend
        if backend is not None and backend.kind != "ffmpeg":
            # An ffmpeg index numbers AVFoundation's inputs; odj-audio lists
            # them in its own order, so the same number can be the room mic.
            raise capture_mod.CaptureUnavailable(
                f"ffmpeg_device_idx {ffmpeg_device_idx} numbers ffmpeg's inputs, but REC records "
                f"through {backend.kind} here; start it by device_name instead"
            )
        # A raw index is the scripts' escape hatch and is not listed, so its
        # loopback-or-not is taken as stated.
        return ffmpeg_device_idx, f"avfoundation input {ffmpeg_device_idx}", backend

    def recording_quality(self) -> dict[str, object]:
        """The stored recording quality and every choice with its size per hour."""
        return recording_quality.quality_payload(self.sets_root)

    def set_recording_quality(self, quality_id: str) -> dict[str, object]:
        """Store the quality the NEXT recording uses; a running one keeps its format."""
        recording_quality.write_quality(self.sets_root, quality_id)
        return recording_quality.quality_payload(self.sets_root)

    def remembered_input(self) -> dict[str, str] | None:
        """The source REC last started on, or none; None before any start.

        ``{"kind": "master"}``, ``{"kind": "none"}``, or ``{"kind": "device",
        "name": ...}``. Raises :class:`RememberedInputUnreadable` when the
        file exists but cannot be read or parsed, so a broken store is never
        shown as "nothing remembered yet".
        """
        try:
            parsed: Any = json.loads(self.remembered_input_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise RememberedInputUnreadable(f"{self.remembered_input_path} could not be read: {exc}") from exc
        if parsed in ({"kind": "none"}, {"kind": "master"}):
            return dict(parsed)
        if (
            isinstance(parsed, dict)
            and parsed.keys() == {"kind", "name"}
            and parsed["kind"] == "device"
            and isinstance(parsed["name"], str)
            and parsed["name"]
        ):
            return {"kind": "device", "name": parsed["name"]}
        raise RememberedInputUnreadable(f"{self.remembered_input_path} does not hold an input choice: {parsed!r}")

    def _remember_input(self, choice: dict[str, str]) -> None:
        """Record the started source.

        Runs after the recording is live, so a failed write must not fail the
        start; it is logged as an error, and the stale choice it leaves is
        still a valid one the picker re-checks against connected inputs.
        """
        tmp = self.remembered_input_path.with_suffix(".json.tmp")
        try:
            self.remembered_input_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(choice), encoding="utf-8")
            os.replace(tmp, self.remembered_input_path)
        except OSError as exc:
            _log.error("could not remember the REC input in %s: %s", self.remembered_input_path, exc)

    def _index_of(self, device_name: str, source: RecordSource) -> int:
        devices = self.list_devices()
        matches = [device for device in devices if device.name == device_name]
        if len(matches) > 1:
            raise capture_mod.CaptureUnavailable(
                f"{len(matches)} audio inputs are named {device_name!r}; rename one in "
                "Audio MIDI Setup so REC can tell them apart"
            )
        if not matches:
            connected = ", ".join(repr(device.name) for device in devices) or "none"
            raise capture_mod.CaptureUnavailable(
                f"audio input {device_name!r} is not connected (connected inputs: {connected})"
            )
        if matches[0].loopback != (source == "loopback"):
            kind = "a loopback" if matches[0].loopback else "not a loopback"
            raise RecorderRequestInvalid(
                f"audio input {device_name!r} is {kind} input, so it cannot be source {source!r}"
            )
        return matches[0].index

    def drain_control_stamps(
        self,
        session_id: str,
        stamps: list[RawControlStamp],
    ) -> dict[str, Any]:
        """Drain engine control stamps into ``controls.jsonl`` for a live session."""
        with self._lock:
            recorder = self._recorder
            if recorder is None or recorder.session_id != session_id:
                active = "nothing" if recorder is None else recorder.session_id
                raise RecorderConflict(f"{active} is recording here, not {session_id}")
        written = recorder.drain_control_stamps(stamps)
        return {"session_id": session_id, "controls_written": written}

    def mark_master_tap_attached(self, session_id: str) -> None:
        """Record when the page reported its tap connected (SET-12 timing)."""
        with self._lock:
            recorder = self._recorder
            if recorder is not None and recorder.session_id == session_id and recorder._master is not None:
                recorder._master.mark_tap_attached()

    def note_master_attach_failure(self, session_id: str, reason: str) -> None:
        """Store why master tap attach failed before stop finalizes the session (SETREC-23)."""
        with self._lock:
            recorder = self._recorder
            if recorder is not None and recorder.session_id == session_id:
                recorder.note_master_attach_failure(reason)

    def _count_late_chunk(self, session_id: str) -> None:
        """Count a chunk dropped for a stopped recording; log at INFO once the
        count passes :data:`LATE_CHUNK_CANARY`, and again each time it doubles,
        so a page tap that keeps streaming into a stopped set is visible."""
        count = self._late_chunks.get(session_id, 0) + 1
        self._late_chunks[session_id] = count
        if count == LATE_CHUNK_CANARY + 1 or (count > LATE_CHUNK_CANARY + 1 and (count & (count - 1)) == 0):
            _log.info(
                "master mix: %d late chunks for stopped recording %s; a page tap is still streaming",
                count,
                session_id,
            )

    def write_master_pcm(self, session_id: str, *, stream: str, seq: int, sample_rate: int, pcm: bytes) -> None:
        """Append one master-mix chunk to the live recording (SET-12).

        Raises :class:`MasterMixRecordingStopped` for a chunk that was in
        flight when its recording was cleanly stopped (quiet, 410),
        :class:`RecorderConflict` when no owned master-mix recording
        with that id is live, and :class:`MasterMixChunkRefused` for a chunk
        that would leave a hole or is malformed. The file write happens
        outside the service lock so status reads never wait on the disk.
        """
        with self._lock:
            recorder = self._recorder
            if (recorder is None or recorder.session_id != session_id) and (session_id in self._cleanly_stopped):
                self._count_late_chunk(session_id)
                raise MasterMixRecordingStopped(f"recording {session_id} was stopped")
            if recorder is None or recorder.session_id != session_id:
                active = "nothing" if recorder is None else f"session {recorder.session_id}"
                raise RecorderConflict(f"{active} is recording here, not {session_id}")
            writer = recorder._master
            if writer is None:
                raise RecorderConflict(f"session {session_id} records {self._source!r}, not the master mix")
        try:
            writer.append(stream=stream, seq=seq, sample_rate=sample_rate, pcm=pcm)
        except MasterMixRecordingStopped as exc:
            with self._lock:
                if session_id in self._cleanly_stopped:
                    raise
            raise RecorderConflict(recorder.capture_error() or str(exc)) from exc

    def start_stream_encoder(self, session_id: str, *, fmt: str, bitrate_kbps: int) -> dict[str, Any]:
        """Tee the live master recording into an encoder subprocess (STREAM-11486)."""
        with self._lock:
            recorder = self._recorder
            if recorder is None or recorder.session_id != session_id:
                active = "nothing" if recorder is None else f"session {recorder.session_id}"
                raise RecorderConflict(f"{active} is recording here, not {session_id}")
            require_master_source(self._source)
            if self._encoder is not None and self._encoder.status().state == "running":
                raise RecorderConflict(f"a stream encoder is already running for session {session_id}")
            writer = recorder._master
            if writer is None:
                raise RecorderConflict(f"session {session_id} has no master-mix writer")
            rate = writer.sample_rate
            if rate is None:
                raise RecorderConflict(
                    "no master-mix audio has arrived yet, so its sample rate is unknown; "
                    "start the stream once the recording is capturing"
                )
            encoder = MasterMixEncoder(fmt=fmt, bitrate_kbps=bitrate_kbps, sample_rate=rate)
        encoder.start()
        writer.add_tee(encoder.tee)
        with self._lock:
            self._encoder = encoder
        return encoder.status().to_dict()

    def stream_encoder_status(self) -> dict[str, Any] | None:
        with self._lock:
            return None if self._encoder is None else self._encoder.status().to_dict()

    def stop_stream_encoder(self) -> dict[str, Any]:
        with self._lock:
            if self._encoder is None:
                raise RecorderConflict("no stream encoder is running")
            return self._stop_encoder_locked()

    def _stop_encoder_locked(self) -> dict[str, Any]:
        encoder = self._encoder
        assert encoder is not None
        writer = None if self._recorder is None else self._recorder._master
        if writer is not None:
            with contextlib.suppress(ValueError):  # already removed by an earlier stop
                writer.remove_tee(encoder.tee)
        return encoder.stop().to_dict()

    @property
    def stream(self) -> StreamService:
        return self._stream

    def start_stream(self, session_id: str, *, sink: str) -> dict[str, Any]:
        """Tee the live master recording into an RTMP push (STREAM-11743)."""
        with self._lock:
            recorder = self._recorder
            if recorder is None or recorder.session_id != session_id:
                active = "nothing" if recorder is None else f"session {recorder.session_id}"
                raise RecorderConflict(f"{active} is recording here, not {session_id}")
            require_master_source(self._source)
            status = self._stream.status()
            if status is not None and status.get("state") == "running":
                raise RecorderConflict(f"a stream sink is already running for session {session_id}")
            writer = recorder._master
            if writer is None:
                raise RecorderConflict(f"session {session_id} has no master-mix writer")
            rate = writer.sample_rate
            if rate is None:
                raise RecorderConflict(
                    "no master-mix audio has arrived yet, so its sample rate is unknown; "
                    "start the stream once the recording is capturing"
                )
        push = self._stream.start(sink, sample_rate=rate)
        writer.add_tee(push.tee)
        with self._lock:
            self._stream_tee = push.tee
        return push.status().to_dict()

    def stream_status(self) -> dict[str, Any] | None:
        return self._stream.status()

    def stop_stream(self) -> dict[str, Any]:
        with self._lock:
            writer = None if self._recorder is None else self._recorder._master
            tee = self._stream_tee
            if writer is not None and tee is not None:
                with contextlib.suppress(ValueError):
                    writer.remove_tee(tee)
            self._stream_tee = None
        return self._stream.stop()

    def _stop_stream_locked(self) -> dict[str, Any]:
        writer = None if self._recorder is None else self._recorder._master
        tee = self._stream_tee
        if writer is not None and tee is not None:
            with contextlib.suppress(ValueError):
                writer.remove_tee(tee)
        self._stream_tee = None
        return self._stream.stop()

    def active_source(self, name: str) -> Any:
        """Return the named source attached to the owned recorder.

        Raises :class:`RecorderConflict` when nothing is recording, or
        when the live session did not enable this source. Both are the
        caller's problem to fix, so neither is papered over with a
        silently-discarded no-op.
        """
        with self._lock:
            if self._recorder is None:
                raise RecorderConflict(
                    f"no HTTP-owned recorder is active; start one with "
                    f"sources including {name!r} before sending observations"
                )
            source = self._recorder._sources.get(name)
            if source is None:
                raise RecorderConflict(
                    f"session {self._recorder.session_id} is recording without "
                    f"the {name!r} source; its enabled sources are "
                    f"{sorted(self._recorder._sources)}"
                )
            return source

    def stop(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            if self._recorder is None:
                external = record_mod.status(
                    sets_root=self.sets_root,
                    state=SetsState(db_path=self.db_path),
                )
                if external["active"]:
                    raise RecorderConflict(
                        f"session {external['session_id']} belongs to recorder "
                        f"process {external['pid']}; stop it through its owning daemon"
                    )
                raise RecorderConflict("no HTTP-owned recorder is active")
            if self._recorder.session_id != session_id:
                raise RecorderConflict(
                    f"session {self._recorder.session_id} is active, not {session_id}"
                )
            if self._encoder is not None:
                self._stop_encoder_locked()
            stream_status = self._stream.status()
            if stream_status is not None and stream_status.get("state") == "running":
                self._stop_stream_locked()
            recorder = self._recorder
            manifest = record_mod.stop(recorder)
            status = self._idle_status()
            if manifest is None and recorder.capture_state() == "failed":
                status = {
                    **self._owned_status(recorder),
                    "active": False,
                    "pid": None,
                    "owned": False,
                }
            elif self._source == "master":
                self._cleanly_stopped = [*self._cleanly_stopped[-7:], self._recorder.session_id]
                self._late_chunks = {k: v for k, v in self._late_chunks.items() if k in self._cleanly_stopped}
            self._recorder = None
            self._source = None
        return status

    def recover_stale(self, session_id: str, expected_pid: int) -> dict[str, Any]:
        """Finalize a crashed recorder only after proving its PID is not live."""
        with self._lock:
            if self._recorder is not None:
                raise RecorderConflict("the HTTP-owned recorder is still active")
            external = record_mod.status(
                sets_root=self.sets_root,
                state=SetsState(db_path=self.db_path),
            )
            if not external["active"]:
                raise RecorderConflict("no stale recorder is present")
            if external["session_id"] != session_id or external["pid"] != expected_pid:
                raise RecorderConflict("recorder ownership changed; refresh before recovery")
            if _pid_is_running(expected_pid):
                raise RecorderConflict(f"recorder process {expected_pid} is still running")
            record_mod.finalize(
                session_id,
                sets_root=self.sets_root,
                state=SetsState(db_path=self.db_path),
            )
        return self._idle_status()

    def stop_owned_on_shutdown(self) -> None:
        """Settle any live HTTP-owned recorder before the daemon exits.

        SETREC-15677: the closed recording is written down so the next start
        asks the owner instead of carrying on (or starting a new set) by itself.
        """
        with self._lock:
            if self._recorder is None:
                return
            interrupted = {
                "session_id": self._recorder.session_id,
                "source": self._source,
                "device_name": self._recorder.config.capture_input_name,
                "sources": list(self._recorder.config.sources),
                "interrupted_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
            }
            if self._encoder is not None:
                self._stop_encoder_locked()
            stream_status = self._stream.status()
            if stream_status is not None and stream_status.get("state") == "running":
                self._stop_stream_locked()
            record_mod.stop(self._recorder)
            self._recorder = None
            self._source = None
            self._write_interrupted(interrupted)

    # -----------------------------------------------------------------------
    # SETREC-15677: the continue question and the first-play auto start
    # -----------------------------------------------------------------------

    def _read_interrupted(self) -> dict[str, Any] | None:
        try:
            parsed: Any = json.loads(self.interrupted_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        if not isinstance(parsed, dict) or not isinstance(parsed.get("session_id"), str):
            raise ValueError(f"{self.interrupted_path} does not hold an interrupted recording: {parsed!r}")
        return parsed

    def _write_interrupted(self, interrupted: dict[str, Any]) -> None:
        self.interrupted_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.interrupted_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(interrupted), encoding="utf-8")
        tmp.replace(self.interrupted_path)
        self._continue_pending = interrupted

    def _clear_interrupted(self) -> None:
        self.interrupted_path.unlink(missing_ok=True)
        self._continue_pending = None

    def _public_continue_pending(self) -> dict[str, str] | None:
        pending = self._continue_pending
        if pending is None:
            return None
        return {"session_id": pending["session_id"], "interrupted_at": pending["interrupted_at"]}

    def continue_pending(self) -> dict[str, str] | None:
        """The recording waiting on "Continue recording from where you were?", or None."""
        with self._lock:
            return self._public_continue_pending()

    def continue_pending_source(self) -> RecordSource | None:
        """What the waiting recording recorded, so a continue can re-tap the master mix."""
        with self._lock:
            return None if self._continue_pending is None else self._continue_pending["source"]

    def answer_continue(self, answer: ContinueAnswer) -> dict[str, Any]:
        """Continue appends to the interrupted set and marks the gap; stop leaves it closed."""
        if answer not in ("continue", "stop"):
            raise RecorderRequestInvalid(f"answer must be continue or stop, got {answer!r}")
        with self._lock:
            pending = self._continue_pending
            if pending is None:
                raise RecorderConflict("no recording is waiting on the continue question")
            if self._recorder is not None:
                raise RecorderConflict(f"session {self._recorder.session_id} is already recording")
            if answer == "stop":
                self._clear_interrupted()
                return self._idle_status()
        source: RecordSource = pending["source"]
        device_name = pending.get("device_name") if source in _DEVICE_SOURCES else None
        device_idx, device_label, backend = self._resolve_input(source, None, device_name)
        with self._lock:
            if self._continue_pending is not pending:
                raise RecorderConflict("the continue question was answered meanwhile")
            resumed_at = datetime.now(UTC)
            interrupted_at = datetime.fromisoformat(pending["interrupted_at"])
            config = record_mod.RecorderConfig(
                sources=tuple(pending["sources"]),
                capture_device_name=device_label,
                ffmpeg_device_idx=device_idx,
                capture_input_name=device_name,
                capture_backend=backend,
                master_mix=source == "master",
                capture_disabled=source == "none" or not (self.capture_enabled or source == "master"),
            )
            recorder = record_mod.resume(
                pending["session_id"],
                config=config,
                sets_root=self.sets_root,
                state=SetsState(db_path=self.db_path),
                gap={
                    "interrupted_at": pending["interrupted_at"],
                    "resumed_at": resumed_at.isoformat(timespec="milliseconds"),
                    "gap_s": round((resumed_at - interrupted_at).total_seconds(), 3),
                },
            )
            recorder.start_threads()
            self._recorder = recorder
            self._source = source
            self._clear_interrupted()
            return self._owned_status(recorder)

    def auto_start_enabled(self) -> bool:
        """Whether the first deck play starts REC (SETREC-11802b); on until switched off."""
        try:
            parsed: Any = json.loads(self.auto_start_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return True
        if not isinstance(parsed, dict) or not isinstance(parsed.get("enabled"), bool):
            raise ValueError(f"{self.auto_start_path} does not hold an auto start choice: {parsed!r}")
        return parsed["enabled"]

    def set_auto_start(self, enabled: bool) -> bool:
        self.auto_start_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.auto_start_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"enabled": enabled}), encoding="utf-8")
        tmp.replace(self.auto_start_path)
        return enabled


def _segment_bytes(session_dir: Path) -> int:
    """Bytes on disk across the session's audio segments, for every source."""
    total = 0
    for segment in sets_paths.segment_files(session_dir):
        with contextlib.suppress(FileNotFoundError):
            total += segment.stat().st_size
    return total


def _pid_is_running(pid: int) -> bool:
    return pid > 0 and pid_is_alive(pid)


def wav_pcm_duration_s(path: Path) -> float:
    """Return the PCM duration of one 16-bit WAV segment (SETREC-11802)."""
    with wave.open(str(path), "rb") as handle:
        rate = handle.getframerate()
        if rate <= 0:
            raise ValueError(f"{path.name} has non-positive sample rate {rate}")
        return handle.getnframes() / float(rate)


def session_wav_duration_s(session_dir: Path) -> float:
    """Sum every ``audio_*.wav`` segment under ``session_dir``."""
    total = 0.0
    for segment in sorted(session_dir.glob("audio_*.wav")):
        total += wav_pcm_duration_s(segment)
    return total


def recorded_duration_within(
    session_dir: Path,
    *,
    expected_s: float,
    tolerance_s: float = 0.1,
) -> bool:
    """True when recorded WAV duration is within ``tolerance_s`` of ``expected_s``."""
    if expected_s < 0 or tolerance_s < 0:
        raise ValueError("expected_s and tolerance_s must be non-negative")
    actual = session_wav_duration_s(session_dir)
    return abs(actual - expected_s) <= tolerance_s


__all__ = [
    "LATE_CHUNK_CANARY",
    "RECORD_SOURCES",
    "RecordSource",
    "RecorderConflict",
    "RecorderRequestInvalid",
    "RecorderService",
    "RecorderStartFailed",
    "RememberedInputUnreadable",
    "recorded_duration_within",
    "session_wav_duration_s",
    "wav_pcm_duration_s",
]
