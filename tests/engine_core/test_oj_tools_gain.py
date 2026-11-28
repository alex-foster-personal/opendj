"""OJ's track_gain and track_gain_offset_set against a real engine on loopback.

[if] the gain tools drop the user's dB, keep a cleared one, or send an out-of-range one [then] OJ mis-levels a deck, [else stop].

The auto gain GET reads the ``auto_gain`` target from ui-prefs, which the shared
``oj_tool_rig`` engine would read from the real ``private-path-redacted``; this file serves
its own engine over a temp data dir (default target -12 LUFS) and reuses the
rig's seed and :class:`OjRig` caller. Loudness is seeded as stored analysis
rows, never measured: the GET reads stored lanes and analyses nothing.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn

from apps.analysis import store as analysis_store
from apps.analysis_loudness.http import auto_gain
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.oj_tools import gain
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, seed_library
from tests.waits import start_uvicorn_in_thread

STAMP = "2026-11-13T00:00:00+00:00"
#: -15 LUFS peaking at -6 dBTP under the default -12 LUFS target: analysed +3 dB, no peak limit.
MEASURED = "oj-001"
UNMEASURED = "oj-002"


def _seed_loudness(db: Path, stable_id: str, lufs: float, dbtp: float) -> None:
    conn = analysis_store.open_conn(db)
    try:
        for field, value in (("loudness_lufs", lufs), ("loudness_dbtp", dbtp)):
            conn.execute(
                "INSERT INTO analysis_projection (stable_id, field, value, status, reason, "
                "confidence, backend, backend_version, updated_at) "
                "VALUES (?, ?, ?, 'ok', NULL, 1.0, 'own_loudness.backfill', '1.0.0', ?)",
                (stable_id, field, value, STAMP),
            )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def _gain_rig(tmp_path: Path) -> Iterator[OjRig]:
    """A loopback engine whose ui-prefs and state.db live under ``tmp_path/data``."""
    data_dir = tmp_path / "data"
    db = data_dir / "state" / "state.db"
    db.parent.mkdir(parents=True)
    seed_library(db, SEED_TRACKS)
    _seed_loudness(db, MEASURED, lufs=-15.0, dbtp=-6.0)
    app = create_app(
        backend=SqliteBackend(db),
        hostname="test-host",
        state_db_path=str(db),
        mount_frontend=False,
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    app.state.data_dir = data_dir
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server, thread = start_uvicorn_in_thread(config, what="the OJ gain tool engine")
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield OjRig(base_url=f"http://127.0.0.1:{port}")
    finally:
        server.should_exit = True
        thread.join(timeout=15.0)


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with _gain_rig(tmp_path) as running:
        yield running


def _dead_rig() -> OjRig:
    """A rig pointed at a loopback port nothing listens on: any request fails engine_unreachable."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return OjRig(base_url=f"http://127.0.0.1:{port}")


def test_a_plus_two_db_offset_is_what_track_gain_reports(rig: OjRig) -> None:
    """[if] OJ sets a +2 dB offset [then] track_gain reports user and effective offset 2 over the analysed 3, [else stop]."""
    before = rig.run_tool("track_gain", {"stable_id": MEASURED})
    assert (before["status"], before["analysed_offset_db"], before["user_offset_db"]) == ("analysed", 3.0, None)
    answer = rig.run_tool("track_gain_offset_set", {"stable_id": MEASURED, "offset_db": 2})
    assert (answer["status"], answer["effective_offset_db"]) == ("user", 2.0)
    after = rig.run_tool("track_gain", {"stable_id": MEASURED})
    assert (after["status"], after["user_offset_db"], after["effective_offset_db"]) == ("user", 2.0, 2.0)
    assert after["analysed_offset_db"] == 3.0
    assert set(after) == set(gain.GAIN_FIELDS)


def test_null_clears_the_offset_and_the_analysed_one_applies_again(rig: OjRig) -> None:
    """[if] OJ sets null after a user offset [then] user_offset_db is None and the analysed +3 dB applies, [else stop]."""
    rig.run_tool("track_gain_offset_set", {"stable_id": MEASURED, "offset_db": -4.5})
    cleared = rig.run_tool("track_gain_offset_set", {"stable_id": MEASURED, "offset_db": None})
    assert (cleared["status"], cleared["user_offset_db"], cleared["effective_offset_db"]) == ("analysed", None, 3.0)
    assert rig.run_tool("track_gain", {"stable_id": MEASURED}) == cleared


def test_an_unmeasured_track_reads_not_analysed_at_zero(rig: OjRig) -> None:
    """[if] track_gain reads a track with no stored loudness [then] it reports not_analysed at 0 dB with a reason, [else stop]."""
    answer = rig.run_tool("track_gain", {"stable_id": UNMEASURED})
    assert (answer["status"], answer["effective_offset_db"]) == ("not_analysed", 0.0)
    assert answer["loudness_reason"]


@pytest.mark.parametrize(
    "args",
    [
        {"stable_id": MEASURED, "offset_db": auto_gain.OFFSET_MAX_DB + 0.5},
        {"stable_id": MEASURED, "offset_db": auto_gain.OFFSET_MIN_DB - 0.5},
        {"stable_id": MEASURED, "offset_db": "2"},
        {"stable_id": MEASURED, "offset_db": True},
        {"stable_id": MEASURED},
        {"stable_id": " ", "offset_db": 2},
    ],
)
def test_out_of_range_or_missing_offset_fails_before_any_request(args: dict[str, object]) -> None:
    """[if] offset_db is outside the route range, not a number or missing [then] it fails invalid_arguments with no request, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        _dead_rig().run_tool("track_gain_offset_set", args)
    assert caught.value.code == "invalid_arguments"


def test_the_bounds_are_the_routes_own_and_the_route_takes_both_edges(rig: OjRig) -> None:
    """[if] the tool's range drifts from the route's OFFSET_MIN_DB..OFFSET_MAX_DB [then] OJ refuses or sends a value it should not, [else stop]."""
    assert (gain.OFFSET_MIN_DB, gain.OFFSET_MAX_DB) == (auto_gain.OFFSET_MIN_DB, auto_gain.OFFSET_MAX_DB)
    schema = rig.tool("track_gain_offset_set").parameters["properties"]["offset_db"]
    assert (schema["minimum"], schema["maximum"]) == (auto_gain.OFFSET_MIN_DB, auto_gain.OFFSET_MAX_DB)
    for edge in (auto_gain.OFFSET_MIN_DB, auto_gain.OFFSET_MAX_DB):
        answer = rig.run_tool("track_gain_offset_set", {"stable_id": MEASURED, "offset_db": edge})
        assert answer["user_offset_db"] == edge


def test_gates_are_read_for_the_read_and_confirm_for_the_write(rig: OjRig) -> None:
    """[if] track_gain is not read or track_gain_offset_set is not confirm [then] a gain write skips approval, [else stop]."""
    assert (rig.tool("track_gain").gate, rig.tool("track_gain_offset_set").gate) == ("read", "confirm")


def test_an_unknown_id_fails_engine_error_naming_404(rig: OjRig) -> None:
    """[if] either gain tool gets an unknown id [then] it fails engine_error naming 404, [else stop]."""
    for name, args in (("track_gain", {}), ("track_gain_offset_set", {"offset_db": 1})):
        with pytest.raises(ToolFailure) as caught:
            rig.run_tool(name, {"stable_id": "no-such/track", **args})
        assert caught.value.code == "engine_error"
        assert "-> 404" in caught.value.message
