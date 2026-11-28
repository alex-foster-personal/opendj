"""Shared helpers for PR #1549 review regression tests.

Split from ``test_review_regressions.py`` under the 600-line-per-file gate
(#11007, parent #1390). Re-exported from the entry point for callers that
imported helpers from there.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

from apps.analysis import selection
from apps.analysis.record import AnalysisRecord
from apps.shared.state import db as state_db

STAMP = "2026-01-01T00:00:00Z"


def _app_on(path):
    """An app whose SERVING backend is the same database the endpoint writes.

    `create_app()` defaults to InMemoryBackend, and the endpoint now refuses
    to persist a lane default on one -- a promotion the running backend
    cannot read would report `own` while /tracks kept serving rekordbox
    (Codex P1). These tests want the real pairing, so they wire it.
    """
    from apps.webui.server.app import create_app
    from apps.webui.server.sqlite_backend import SqliteBackend

    app = create_app()
    app.state.analysis_db_path = path
    app.state.backend = SqliteBackend(path)
    return app


def _bare_db(tmp_path):
    """A state.db with the Phase 5 schema and NO analysis tables at all."""
    path = tmp_path / "state.db"
    state_db.open_rw(path).close()
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, created_at, updated_at) "
        "VALUES ('t1', 'inferred', 'x', ?, ?)",
        (STAMP, STAMP),
    )
    conn.execute(
        "INSERT INTO track_fields (stable_id, field_name, value_json, source, "
        "confidence, modified_at) VALUES ('t1', 'key', '\"5A\"', 'rekordbox', 1.0, ?)",
        (STAMP,),
    )
    conn.commit()
    return path, conn


def _legacy_with_downbeats(stable_id: str, when: datetime) -> AnalysisRecord:
    return AnalysisRecord(
        stable_id=stable_id,
        backend="librosa-only",
        backend_version="librosa==0.10.2",
        analyzed_at=when,
        duration_s=200.0,
        sample_rate=44100,
        bpm=128.0,
        bpm_confidence=0.9,
        key_camelot="8A",
        key_openkey="1m",
        key_confidence=0.8,
        energy=5,
        downbeats_s=[0.0, 1.875, 3.75, 5.625],
    )


_AGENT_JOIN_TIMEOUT_S = 15.0


@contextlib.contextmanager
def _request_toggle_barrier(lane: str, expected: str, *, timeout_s: float = 10.0):
    """Observe the in-flight PUT's own ``write_toggle`` and signal an Event.

    A value poll of ``get_toggle`` raced on loaded runners (issue #4500); the
    agent thread must wait until this request's write completes, not until the
    live toggle happens to match.
    """
    original = selection.write_toggle
    wrote = threading.Event()

    def _observe(observed_lane: str, new: str, **kwargs):
        result = original(observed_lane, new, **kwargs)
        if observed_lane == lane and new == expected and result is not None:
            wrote.set()
        return result

    selection.write_toggle = _observe  # type: ignore[method-assign]
    try:
        yield wrote, timeout_s
    finally:
        selection.write_toggle = original


@contextlib.contextmanager
def _run_agent(target, *, join_timeout_s: float = _AGENT_JOIN_TIMEOUT_S):
    errors: list[BaseException] = []

    def _body() -> None:
        try:
            target()
        except BaseException as exc:
            errors.append(exc)
            raise

    agent = threading.Thread(target=_body)
    agent.start()
    try:
        yield agent
    finally:
        agent.join(timeout=join_timeout_s)
        assert not agent.is_alive(), "concurrent agent thread hung"
        if errors:
            raise errors[0]


def _wait_for_request_toggle(wrote: threading.Event, lane: str, expected: str, *, timeout_s: float) -> None:
    if wrote.wait(timeout=timeout_s):
        return
    raise AssertionError(f"the request never wrote {lane} toggle {expected!r}")
