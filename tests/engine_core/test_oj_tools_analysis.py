"""OJ's analysis_queue and analysis_order against a real engine on loopback (oj_tool_rig).

[if] OJ offers a kind the route refuses or an order skips the user's approval [then] OJ breaks analysis, [else stop].

The queue and order routes read the GLOBAL ``state_paths.STATE_DB`` (``open_ro``)
and the process-wide refresh slot (``ingest_job._JOBS``), not the rig's
``state_db_path``, so :func:`rig` points STATE_DB at the rig's temp DB and the
ui-prefs root at a temp dir, and every test starts from an empty slot.

No test here starts an analysis job: a new order spawns the real analysis CLI,
so orders are only made (a) for a track with no audio file, which the route
refuses before the slot is claimed, or (b) as the same order already in the
slot, which the route answers by joining it. Each test asserts the slot holds
nothing it did not put there.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.shared.state import db as state_db
from apps.shared.state import paths as state_paths
from apps.webui.server.routes import ingest_job, ui_prefs
from apps.webui.server.routes.ingest_scope import ORDERABLE_ANALYSIS_KINDS, TrackAnalysisKind
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: Nothing listens here, so a tool that sent a request would fail engine_unreachable.
DEAD_ENGINE = "http://127.0.0.1:9"


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    root = tmp_path_factory.mktemp("oj-analysis")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(state_paths, "STATE_DB", root / "state.db")
        patch.setattr(ui_prefs, "DATA_DIR", root / "data")
        with oj_rig(root) as running:
            _give_a_file(root, "oj-003")
            yield running


def _give_a_file(root: Path, stable_id: str) -> None:
    """Point one seeded track at a real (not decodable) file so the queue has one pending row."""
    audio = root / f"{stable_id}.mp3"
    audio.write_bytes(b"not audio; no test here starts the analyzer")
    conn = state_db.open_rw(root / "state.db")
    try:
        conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = ?", (str(audio), stable_id))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def empty_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest_job._JOBS, "current", None)
    monkeypatch.setattr(ingest_job._JOBS, "last_unmapped", None)


def _in_flight_order(stable_id: str, kind: str) -> ingest_job._RefreshJob:
    """A queued one-track order in the slot, with no worker behind it."""
    job = ingest_job._RefreshJob(
        started_at=time.time(), steps=["analysis"], scope="track", analysis_orders={stable_id: kind}
    )
    ingest_job._JOBS.current = job
    return job


def _dead_run(name: str, args: dict[str, object], rig: OjRig) -> object:
    return asyncio.run(rig.tool(name).run(ToolContext(base_url=DEAD_ENGINE, audible=False), args))


def test_queue_reads_the_rig_library_and_trims_rows(rig: OjRig) -> None:
    """[if] analysis_queue reads another library or hands the model file paths and logs [then] fail, [else stop]."""
    result = rig.run_tool("analysis_queue", {})
    assert result["unmapped"] == 1
    assert result["pending"] == 1
    assert result["items"] == [{"stable_id": "oj-003", "title": "Morning Glass"}]
    assert result["more"] is False
    assert set(result["job"]) == {"running", "phase", "steps", "current_step", "step_done", "step_total", "error"}
    assert result["job"]["phase"] == "idle"
    assert result["auto_drain"] is False
    assert "orders" not in result
    assert ingest_job._JOBS.current is None


def test_an_order_for_a_known_track_and_kind_is_listed_by_analysis_queue(rig: OjRig) -> None:
    """[if] OJ orders beatgrid for oj-001 [then] analysis_queue with that stable_id lists the queued order, [else stop]."""
    job = _in_flight_order("oj-001", "beatgrid")
    ordered = rig.run_tool("analysis_order", {"stable_id": "oj-001", "kind": "beatgrid"})
    assert ordered == {"stable_id": "oj-001", "kind": "beatgrid", "phase": "queued"}
    listed = rig.run_tool("analysis_queue", {"stable_id": "oj-001"})
    assert listed["orders"] == [ordered]
    assert listed["job"]["phase"] == "queued"
    assert listed["job"]["steps"] == ["analysis"]
    assert rig.run_tool("analysis_queue", {"stable_id": "oj-002"})["orders"] == []
    assert ingest_job._JOBS.current is job


def test_an_order_for_a_track_with_no_audio_file_fails_engine_error_422_and_claims_no_slot(rig: OjRig) -> None:
    """[if] OJ orders key for a track with no file here [then] engine_error names 422 and no job starts, [else stop]."""
    with pytest.raises(ToolFailure) as failure:
        rig.run_tool("analysis_order", {"stable_id": "oj-002", "kind": "key"})
    assert failure.value.code == "engine_error"
    assert "-> 422" in str(failure.value)
    assert "not an on-disk library track" in str(failure.value)
    assert ingest_job._JOBS.current is None


@pytest.mark.parametrize(
    "args",
    [
        {"stable_id": "oj-001", "kind": "cues"},
        {"stable_id": "oj-001", "kind": "waveform"},
        {"stable_id": "oj-001", "kind": "Beatgrid"},
        {"stable_id": "oj-001", "kind": True},
        {"stable_id": "oj-001"},
        {"kind": "beatgrid"},
        {"stable_id": " ", "kind": "beatgrid"},
    ],
)
def test_a_kind_or_track_the_route_refuses_fails_invalid_arguments_before_any_request(
    rig: OjRig, args: dict[str, object]
) -> None:
    """[if] analysis_order gets a bad kind or no stable_id [then] it fails invalid_arguments with no request, [else stop]."""
    with pytest.raises(ToolFailure) as failure:
        _dead_run("analysis_order", args, rig)
    assert failure.value.code == "invalid_arguments"


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": 51}, {"limit": True}, {"stable_id": ""}])
def test_a_bad_queue_argument_fails_invalid_arguments_before_any_request(rig: OjRig, args: dict[str, object]) -> None:
    """[if] analysis_queue gets a limit out of range or an empty stable_id [then] invalid_arguments, no request, [else stop]."""
    with pytest.raises(ToolFailure) as failure:
        _dead_run("analysis_queue", args, rig)
    assert failure.value.code == "invalid_arguments"


def test_analysis_order_is_confirm_gated_and_analysis_queue_is_a_read(rig: OjRig) -> None:
    """[if] analysis_order runs without the user's approval or analysis_queue asks for it [then] fail, [else stop]."""
    assert rig.tool("analysis_order").gate == "confirm"
    assert rig.tool("analysis_queue").gate == "read"


def test_the_kind_enum_is_the_set_the_order_route_accepts(rig: OjRig) -> None:
    """[if] the kind enum drifts from the route's ORDERABLE_ANALYSIS_KINDS or RefreshIn kinds [then] fail, [else stop]."""
    enum = rig.tool("analysis_order").parameters["properties"]["kind"]["enum"]
    assert enum == sorted(ORDERABLE_ANALYSIS_KINDS)
    assert set(enum) == set(get_args(TrackAnalysisKind))
