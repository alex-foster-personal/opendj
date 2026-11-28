"""CLI + real-HTTP tests for S5/S12 KPI capture.

Unreachable-engine always runs. S12 talks to a live uvicorn hub (production
sync router, default HttpTransport). S5 runs only when a local library exists.

[if] an unreachable engine writes a numeric ledger value [then] fail, [else stop].
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI

from apps.sync_hub import client, service
from scripts.perf.capture_kpis import main
from scripts.perf.kpi_scorecard import UNKNOWN, UNMEASURED, score_scenarios
from tests.cloudsync.test_hub_sync import (
    _DEV_A,
    _T0,
    _insert_track,
    _open,
)

pytestmark = pytest.mark.requirement("PERF-CAPTURE-01")

_REPO = Path(__file__).resolve().parents[2]
_MASTER = _REPO / "data" / "master.plain.db"
_STATE = _REPO / "data" / "state" / "state.db"
_S5_REQUIRED = "packaged_deck_load_total_ms"
_S12_REQUIRED = ("cloudsync_first_sync_s", "cloudsync_noop_sync_s")
_SEEDED = ("trk-s12-a", "trk-s12-b", "trk-s12-c")


def _closed_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _free_port() -> int:
    return _closed_local_port()


def _shipped_map() -> dict:
    return json.loads((_REPO / "docs" / "perf" / "kpi-map.json").read_text())


def _score(sid: str, entries: list[dict]) -> object:
    kpi_map = {"scenarios": {sid: _shipped_map()["scenarios"][sid]}}
    (score,) = score_scenarios(kpi_map, entries, _dt.datetime.now(_dt.UTC).date())
    return score


def _load_entries(ledger: Path) -> list[dict]:
    return json.loads(ledger.read_text(encoding="utf-8"))["entries"]


def test_unreachable_engine_writes_error_rows_never_a_number(tmp_path: Path) -> None:
    port = _closed_local_port()
    ledger = tmp_path / "kpi-ledger.json"
    code = main(
        [
            "--engine",
            f"http://127.0.0.1:{port}",
            "--scenario",
            "S5,S12",
            "--hub",
            f"http://127.0.0.1:{port}",
            "--ledger",
            str(ledger),
        ]
    )
    assert code == 1
    entries = _load_entries(ledger)
    names = {row["kpi"] for row in entries}
    assert _S5_REQUIRED in names
    assert set(_S12_REQUIRED) <= names
    assert "cloudsync_local_digest_s" not in names, "a context KPI must not manufacture an error row"
    for row in entries:
        assert row.get("value") is None
        assert row.get("status") == "error"
        assert row.get("measured") is False
        assert "engine unreachable" in str(row.get("note", ""))
        assert not isinstance(row.get("value"), (int, float)) or isinstance(row.get("value"), bool)


def _make_hub_app(hub_dir: Path, spoke_dir: Path, track_count: int) -> FastAPI:
    app = FastAPI()
    app.state.state_db_path = str(client.state_db_path(hub_dir))
    app.state.sync_hub_data_dir = str(hub_dir)
    app.state.sync_hub_machine_name = "hub"
    app.include_router(service.router, prefix="/api/v1")

    @app.get("/api/v1/health")
    def health() -> dict:
        return {
            "status": "ok",
            "state_db": {
                "path": str(client.state_db_path(spoke_dir)),
                "tracks": track_count,
            },
        }

    return app


def _start_hub(
    hub_dir: Path, spoke_dir: Path, track_count: int
) -> tuple[str, object, threading.Thread]:
    port = _free_port()
    config = uvicorn.Config(
        _make_hub_app(hub_dir, spoke_dir, track_count),
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10.0
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("the live hub did not start within 10s")
    return f"http://127.0.0.1:{port}", server, thread


def _stop_hub(server: object, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=10.0)


def _seed_spoke(spoke: Path) -> int:
    conn = _open(spoke)
    try:
        for sid in _SEEDED:
            _insert_track(conn, sid, title=sid, updated_at=_T0, origin=_DEV_A)
        conn.commit()
    finally:
        conn.close()
    return len(_SEEDED)


@pytest.fixture
def _no_hub_env() -> Iterator[None]:
    previous = os.environ.pop("MDT_IS_HUB", None)
    try:
        yield
    finally:
        if previous is not None:
            os.environ["MDT_IS_HUB"] = previous


def test_s12_live_hub_writes_numeric_pair(_no_hub_env: None, tmp_path: Path) -> None:
    hub_dir = tmp_path / "hub"
    spoke = tmp_path / "spoke"
    track_count = _seed_spoke(spoke)
    url, server, thread = _start_hub(hub_dir, spoke, track_count)
    ledger = tmp_path / "kpi-ledger.json"
    try:
        code = main(
            [
                "--engine",
                url,
                "--scenario",
                "S12",
                "--hub",
                url,
                "--data-dir",
                str(spoke),
                "--ledger",
                str(ledger),
            ]
        )
    finally:
        _stop_hub(server, thread)
    assert code == 0, ledger.read_text(encoding="utf-8") if ledger.exists() else "no ledger"
    entries = _load_entries(ledger)
    by_kpi = {row["kpi"]: row for row in entries}
    first = by_kpi["cloudsync_first_sync_s"]
    noop = by_kpi["cloudsync_noop_sync_s"]
    assert isinstance(first["value"], (int, float))
    assert isinstance(noop["value"], (int, float))
    assert first["capture_id"] == noop["capture_id"]
    assert "perf-capture" in first["capture_id"]
    assert "kind=first" in first["note"]
    assert "kind=noop" in noop["note"]
    assert f"denominator={track_count} tracks" in first["note"]
    assert "denominator=present" in first["note"]
    assert "unreachable" in first["note"]
    assert f"denominator={track_count} tracks" in noop["note"]
    assert "denominator=present" in noop["note"]
    local_digest = by_kpi["cloudsync_local_digest_s"]
    assert isinstance(local_digest["value"], (int, float))
    assert local_digest["capture_id"] == first["capture_id"]
    assert "kind=first" in local_digest["note"]
    assert f"denominator={track_count} tracks" in local_digest["note"]
    assert "denominator=present" in local_digest["note"]
    hub_digest = by_kpi["cloudsync_digest_s"]
    assert isinstance(hub_digest["value"], (int, float))
    assert hub_digest["capture_id"] == first["capture_id"]
    assert "kind=first" in hub_digest["note"]
    assert 0 <= local_digest["value"] <= first["value"], "the local digest is one timed phase inside the first sync"
    assert 0 <= hub_digest["value"] <= first["value"], "the hub digest is one timed phase inside the first sync"
    s12 = _shipped_map()["scenarios"]["S12"]
    assert [req["kpi"] for req in s12["required"]] == list(_S12_REQUIRED)
    assert {"cloudsync_local_digest_s", "cloudsync_digest_s"} <= set(s12["context_kpis"])
    score = _score("S12", entries)
    assert score.verdict not in {UNKNOWN, UNMEASURED}


def _discover_audio_ids(engine: str) -> dict[str, str] | None:
    import urllib.request

    req = urllib.request.Request(f"{engine}/api/v1/tracks?available=true&limit=50")
    with urllib.request.urlopen(req, timeout=60) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    items = payload.get("items") or payload.get("tracks") or []
    found: list[str] = []
    stemmed = ""
    for item in items:
        sid = item.get("stable_id") or item.get("id")
        if not sid:
            continue
        audio = urllib.request.Request(f"{engine}/api/v1/tracks/{sid}/audio")
        try:
            with urllib.request.urlopen(audio, timeout=120) as resp:
                ctype = resp.headers.get("Content-Type", "")
                body = resp.read()
        except OSError:
            continue
        if not str(ctype).startswith("audio/") or not body:
            continue
        found.append(str(sid))
        stems = urllib.request.Request(f"{engine}/api/v1/tracks/{sid}/stems")
        try:
            with urllib.request.urlopen(stems, timeout=30) as resp:
                if resp.status == 200:
                    stemmed = str(sid)
        except OSError:
            pass
        if len(found) >= 3 and stemmed:
            break
    if not found:
        return None
    small = found[0]
    large = found[-1]
    return {
        "small": small,
        "large": large,
        "stemmed": stemmed or small,
    }


def test_s5_live_engine_when_library_exists(tmp_path: Path) -> None:
    if not _MASTER.exists() or not _STATE.exists():
        pytest.skip("UNAVAILABLE: no local library for S5 live capture")
    from apps.webui.server.app import create_app
    from apps.webui.server.sqlite_backend import make_backend

    app = create_app(
        backend=make_backend(_STATE),
        bind_host="127.0.0.1",
        state_db_path=str(_STATE),
        mount_frontend=False,
        auto_analyze=False,
        lyric_index=False,
    )
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15.0
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("the live engine did not start within 15s")
    engine = f"http://127.0.0.1:{port}"
    ledger = tmp_path / "kpi-ledger.json"
    try:
        ids = _discover_audio_ids(engine)
        if ids is None:
            pytest.skip("UNAVAILABLE: no local library for S5 live capture")
        code = main(
            [
                "--engine",
                engine,
                "--scenario",
                "S5",
                "--data-dir",
                str(_REPO / "data"),
                "--track-small",
                ids["small"],
                "--track-large",
                ids["large"],
                "--track-stemmed",
                ids["stemmed"],
                "--ledger",
                str(ledger),
            ]
        )
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)
    assert code == 0, ledger.read_text(encoding="utf-8") if ledger.exists() else "no ledger"
    entries = _load_entries(ledger)
    packaged = [row for row in entries if row["kpi"] == _S5_REQUIRED]
    assert packaged
    notes = " ".join(str(row.get("note", "")) for row in packaged)
    has_warm = "warm" in notes and "cold" not in str(packaged[-1].get("note", ""))
    has_cold = any("cold" in str(row.get("note", "")) for row in packaged)
    assert has_warm or has_cold
    for row in packaged:
        note = str(row.get("note", "")).lower()
        named = ("warm" in note) + ("cold" in note)
        assert named == 1
    score = _score("S5", entries)
    assert score.verdict not in {UNKNOWN, UNMEASURED}


def test_nightly_s5_scores_when_library_exists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    if not _MASTER.exists() or not _STATE.exists():
        pytest.skip("UNAVAILABLE: no local library for S5 live capture")
    from apps.webui.server.app import create_app
    from apps.webui.server.sqlite_backend import make_backend
    from scripts.perf.perf_kpi_config import PerfKpiConfig, TrackProfile
    from scripts.perf.perf_kpi_nightly import default_probe, run_nightly

    app = create_app(
        backend=make_backend(_STATE),
        bind_host="127.0.0.1",
        state_db_path=str(_STATE),
        mount_frontend=False,
        auto_analyze=False,
        lyric_index=False,
    )
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15.0
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("the live engine did not start within 15s")
    engine = f"http://127.0.0.1:{port}"
    ledger = tmp_path / "kpi-ledger.json"
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    try:
        ids = _discover_audio_ids(engine)
        if ids is None:
            pytest.skip("UNAVAILABLE: no local library for S5 live capture")
        tracks = (
            TrackProfile("small_mp3", ids["small"], "small"),
            TrackProfile("large_mp3", ids["large"], "large"),
            TrackProfile("stemmed_mp3", ids["stemmed"], "stemmed"),
        )
        kpi_config = PerfKpiConfig(
            ledger_path=ledger,
            state_dir=state_dir,
            health_log=state_dir / "health.jsonl",
            history_log=state_dir / "history.jsonl",
            health_state=state_dir / "health-state.json",
            preview_health_url="http://127.0.0.1:8728/api/v1/health",
            preview_engine_label="com.af.opendj-preview-engine",
            scratch_port=_free_port(),
            samples=2,
            machine="test",
            tracks=tracks,
            ledger_worktree=state_dir / "ledger-worktree",
            data_dir=_REPO / "data",
        )
        outcome = run_nightly(
            kpi_config,
            base_url=engine,
            git_sha="live-nightly-sha",
            probe=default_probe,
            file_issue=False,
        )
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)
    assert outcome.exit_code in {0, 3}
    entries = _load_entries(ledger)
    packaged = [row for row in entries if row["kpi"] == _S5_REQUIRED]
    assert packaged
    for row in packaged:
        note = str(row.get("note", "")).lower()
        named = ("warm" in note) + ("cold" in note)
        assert named == 1
    score = _score("S5", entries)
    assert score.verdict not in {UNKNOWN, UNMEASURED}
