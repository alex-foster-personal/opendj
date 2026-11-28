"""Start, stop, resume, finalize and status helpers for set recording."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from apps.shared.paths import DJAY_WORKING_DB, REKORDBOX_WORKING_DB

from . import paths as sets_paths
from .capture import DEFAULT_DEVICE_NAME, CaptureHandle
from .control_events import ControlsJsonl
from .manifest import Manifest, write_manifest
from .record_recorder import Recorder, RecorderConfig
from .record_session import resolve_session_id
from .record_timeline import TimelineJsonl
from .segment_watermark import stamp_session_segments
from .state import SetsState

logger = logging.getLogger(__name__)


def _write_pid(session_dir: Path) -> Path:
    pid_path = session_dir / "recorder.pid"
    pid_path.write_text(str(os.getpid()))
    return pid_path


def _clear_pid(session_dir: Path) -> None:
    pid_path = session_dir / "recorder.pid"
    try:
        pid_path.unlink()
    except FileNotFoundError:
        pass


def _build_recorder(
    *,
    session_id: str,
    sets_root: Path,
    state: SetsState,
    config: RecorderConfig,
    started_at: datetime,
) -> Recorder:
    session_dir = sets_paths.session_dir(session_id, root=sets_root)
    session_dir.mkdir(parents=True, exist_ok=True)
    timeline = TimelineJsonl(session_dir / "timeline.jsonl")
    controls = ControlsJsonl(session_dir / "controls.jsonl")
    return Recorder(
        session_id=session_id,
        session_dir=session_dir,
        config=config,
        state=state,
        timeline=timeline,
        controls=controls,
        session_started_at=started_at,
    )


def start(
    *,
    session_id: str | None = None,
    config: RecorderConfig | None = None,
    sets_root: Path | None = None,
    state: SetsState | None = None,
    now: datetime | None = None,
    capture_factory: Callable[[Recorder], None] | None = None,
    source_factories: (dict[str, Callable[[Recorder], Any]] | None) = None,
) -> Recorder:
    """Bring up a new recorder; NOT launched into a daemon.

    The returned :class:`Recorder` is ready for ``start_threads`` (live
    mode) or ``run_poll_iteration`` (test mode). CLI callers use
    ``start_threads`` + signal handlers.

    ``capture_factory`` + ``source_factories`` let tests inject mock
    sources without monkeypatching. Default factories spin up the real
    ``DjaySource`` / ``RekordboxHistorySource`` against the working
    copies of djay / rekordbox DBs.
    """
    cfg = config or RecorderConfig()
    root = sets_paths.resolve_sets_root(sets_root)
    started = now or datetime.now(UTC)
    sid = resolve_session_id(session_id, root=root, now=started)
    state_obj = state or SetsState()

    # Create DB row + dir BEFORE any side-effecty factories.
    state_obj.open_session(
        sid,
        capture_device=cfg.capture_device_name,
        started_at=started.isoformat(timespec="milliseconds"),
    )
    recorder = _build_recorder(
        session_id=sid,
        sets_root=root,
        state=state_obj,
        config=cfg,
        started_at=started,
    )
    from apps.sets import record as record_public

    record_public._write_pid(recorder.session_dir)
    recorder._emit_simple(
        "session_start",
        {
            "capture_device": cfg.capture_device_name,
            "sources": list(cfg.sources),
        },
    )

    # Capture (ffmpeg).
    if capture_factory is not None:
        capture_factory(recorder)
    elif not cfg.capture_disabled:
        recorder.start_capture()

    # Sources.
    factories = source_factories or _default_source_factories(cfg)
    for name in cfg.sources:
        factory = factories.get(name)
        if factory is None:
            logger.warning("unknown source %r; skipping", name)
            continue
        try:
            obj = factory(recorder)
        except Exception as exc:  # pragma: no cover -- guard
            logger.exception("source factory %s failed", name)
            recorder._emit_simple(
                "source_error",
                {"source": name, "kind": type(exc).__name__, "detail": str(exc)},
            )
            continue
        recorder.attach_source(name, obj)

    return recorder


def stop(
    recorder: Recorder,
    *,
    stop_capture_fn: Callable[[CaptureHandle], int] | None = None,
    ended_at: datetime | None = None,
) -> Manifest | None:
    """Settle the recorder; return no manifest when master capture accepted no frames."""
    from .capture import stop_capture  # late import to keep module light

    end_at = ended_at or datetime.now(UTC)
    recorder._close_master_capture()
    failure = (
        {"capture": "failed", "capture_error": recorder.capture_error()}
        if recorder._terminal_capture_error is not None
        else None
    )
    recorder._emit_simple("session_end", failure)
    recorder.shutdown(stop_capture_fn=stop_capture_fn or stop_capture)
    recorder.state.end_session(
        recorder.session_id,
        ended_at=end_at.isoformat(timespec="milliseconds"),
    )
    _clear_pid(recorder.session_dir)
    if failure is not None:
        return None
    session_row = recorder.state.get_session(recorder.session_id)
    levels = recorder._master.levels() if recorder._master is not None else None
    manifest = Manifest(
        session_id=recorder.session_id,
        started_at=(
            session_row.started_at
            if session_row is not None
            else recorder.session_started_at.isoformat(timespec="milliseconds")
        ),
        ended_at=end_at.isoformat(timespec="milliseconds"),
        capture_device=recorder.config.capture_device_name,
        share_state=session_row.share_state if session_row is not None else "private",
        event_count=recorder.state.count_events(recorder.session_id),
        deck_sources=list(recorder.config.sources),
        mp3_segments=recorder.list_segments(),
        audio_peak_dbfs=None if levels is None else levels["peak_dbfs"],
        clipped_samples=None if levels is None else levels["clipped_samples"],
        clip_events=None if levels is None else levels["clip_events"],
    )
    write_manifest(recorder.session_dir, manifest)
    return manifest


def finalize(
    session_id: str,
    *,
    sets_root: Path | None = None,
    state: SetsState | None = None,
    ended_at: datetime | None = None,
) -> Manifest:
    """Finalise a session without a live :class:`Recorder`.

    This is the crash-recovery / CLI-``stop`` path: the recorder process
    may have died or may live in another process. We rebuild just enough
    state to emit ``session_end`` on the timeline, mark the sets row
    ended, clear the pid, and write ``manifest.json``. No ffmpeg / no
    source threads are touched — those belong to the owning process.

    Codex Phase 12 review finding: the prior CLI-stop only marked the
    DB row ended and unlinked the pid, leaving ``manifest.json`` absent
    and the recording in a broken state for downstream tools.
    """
    root = sets_paths.resolve_sets_root(sets_root)
    state_obj = state or SetsState()
    row = state_obj.get_session(session_id)
    if row is None:
        raise KeyError(f"no set session {session_id!r}")
    started = datetime.fromisoformat(row.started_at)
    session_dir = sets_paths.session_dir(session_id, root=root)
    session_dir.mkdir(parents=True, exist_ok=True)
    timeline = TimelineJsonl(session_dir / "timeline.jsonl")
    controls = ControlsJsonl(session_dir / "controls.jsonl")
    # Minimal recorder view so list_segments() / _emit_simple() work.
    recorder = Recorder(
        session_id=session_id,
        session_dir=session_dir,
        config=RecorderConfig(capture_device_name=row.capture_device or DEFAULT_DEVICE_NAME),
        state=state_obj,
        timeline=timeline,
        controls=controls,
        session_started_at=started,
    )
    end_at = ended_at or datetime.now(UTC)
    if row.ended_at is None:
        recorder._emit_simple("session_end")
    state_obj.end_session(
        session_id,
        ended_at=end_at.isoformat(timespec="milliseconds"),
    )
    _clear_pid(session_dir)
    stamp_session_segments(session_dir)
    session_row = state_obj.get_session(session_id) or row
    manifest = Manifest(
        session_id=session_id,
        started_at=session_row.started_at,
        ended_at=session_row.ended_at or end_at.isoformat(timespec="milliseconds"),
        capture_device=session_row.capture_device or DEFAULT_DEVICE_NAME,
        share_state=getattr(session_row, "share_state", "private") or "private",
        event_count=state_obj.count_events(session_id),
        deck_sources=[],
        mp3_segments=recorder.list_segments(),
        # No live writer here, so no level counters survive: they stay null.
    )
    write_manifest(session_dir, manifest)
    return manifest


def resume(
    session_id: str,
    *,
    config: RecorderConfig | None = None,
    sets_root: Path | None = None,
    state: SetsState | None = None,
    _now: datetime | None = None,
    capture_factory: Callable[[Recorder], None] | None = None,
    source_factories: dict[str, Callable[[Recorder], Any]] | None = None,
    gap: dict[str, Any] | None = None,
) -> Recorder:
    """Re-open an unfinalised session; emits ``session_resume``.

    ``gap`` (SETREC-15677) is the time nothing was recorded, carried on the
    ``session_resume`` event so the set's timeline marks the hole.

    Reads the existing sets row for ``started_at`` (our anchor for
    timestamp_s) so subsequent events line up with the existing
    timeline.jsonl.
    """
    cfg = config or RecorderConfig()
    root = sets_paths.resolve_sets_root(sets_root)
    state_obj = state or SetsState()
    row = state_obj.get_session(session_id)
    if row is None:
        raise KeyError(f"no set session {session_id!r}")
    started = datetime.fromisoformat(row.started_at)
    recorder = _build_recorder(
        session_id=session_id,
        sets_root=root,
        state=state_obj,
        config=cfg,
        started_at=started,
    )
    from apps.sets import record as record_public

    record_public._write_pid(recorder.session_dir)
    recorder._emit_simple(
        "session_resume",
        {"sources": list(cfg.sources)} if gap is None else {"sources": list(cfg.sources), "gap": gap},
    )
    if capture_factory is not None:
        capture_factory(recorder)
    elif not cfg.capture_disabled:
        recorder.start_capture()
    factories = source_factories or _default_source_factories(cfg)
    for name in cfg.sources:
        factory = factories.get(name)
        if factory is None:
            continue
        try:
            obj = factory(recorder)
        except Exception as exc:  # pragma: no cover -- guard
            recorder._emit_simple(
                "source_error",
                {"source": name, "kind": type(exc).__name__, "detail": str(exc)},
            )
            continue
        recorder.attach_source(name, obj)
    return recorder


def _default_source_factories(
    cfg: RecorderConfig,
) -> dict[str, Callable[[Recorder], Any]]:
    """Return factories that build the live deck-state sources."""
    from .sources.djay_source import DjaySource
    from .sources.opendj_source import OpenDjDeckSource
    from .sources.rb_source import RekordboxHistorySource

    def make_djay(rec: Recorder) -> Any:
        return DjaySource(
            session_id=rec.session_id,
            state=rec.state,
            db_path=cfg.djay_db_path or DJAY_WORKING_DB,
            session_started_at=rec.session_started_at,
        )

    def make_rb(rec: Recorder) -> Any:
        return RekordboxHistorySource(
            session_id=rec.session_id,
            state=rec.state,
            db_path=cfg.rb_db_path or REKORDBOX_WORKING_DB,
            session_started_at=rec.session_started_at,
        )

    def make_opendj(rec: Recorder) -> Any:
        # Push-fed: the HTTP ingest calls submit(), this poll drains it.
        return OpenDjDeckSource(
            session_id=rec.session_id,
            state=rec.state,
            session_started_at=rec.session_started_at,
        )

    return {
        "djay_monitor": make_djay,
        "rb_history": make_rb,
        "opendj_decks": make_opendj,
    }


def status(
    *,
    sets_root: Path | None = None,
    state: SetsState | None = None,  # noqa: ARG001 - see below
) -> dict[str, Any]:
    """Return a summary of any active session (pid file present).

    ``state`` is unread here: the answer comes from the pid file on disk, not
    from the sets DB. It stays in the signature under its public name because
    every caller in ``apps/sets/recorder_service.py`` passes it by keyword.
    Commit 17c7e99da renamed it to ``_state`` to satisfy ARG001, which turned
    ``GET /api/v1/sets/recorder/status`` into a 500 on every request -- and
    since the performance page polls that route, it failed every e2e browser
    test in the repo.
    """
    root = sets_paths.resolve_sets_root(sets_root)
    if not root.exists():
        return {"active": False}
    for session_dir in sorted(root.iterdir()):
        if not session_dir.is_dir():
            continue
        pid_path = session_dir / "recorder.pid"
        if not pid_path.exists():
            continue
        try:
            pid = int(pid_path.read_text().strip())
        except ValueError:
            continue
        return {
            "active": True,
            "session_id": session_dir.name,
            "pid": pid,
        }
    return {"active": False}
