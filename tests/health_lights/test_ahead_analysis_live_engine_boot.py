"""Hermetic tests for live-engine boot identity helpers (issues #7582, #13304).

The live module is slow and LANE_IGNORES'd; these run on the sharded lane.

[if] boot helpers accept an impostor [then] fail closed, [else stop].
"""

from __future__ import annotations

import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tests.health_lights.test_ahead_analysis_live_engine import (
    _answers_health,
    _live_engine_timeout_probe,
    _logged_boot_id,
    _lost_port_race,
    _own_job,
    _python_worker_pids,
    _SpawnedEngine,
    _wait_for,
)

pytestmark = pytest.mark.requirement("NATIVE-25")


def test_logged_boot_id_parses_the_ok_line(tmp_path: Path) -> None:
    """[if] the engine prints boot_id on the OK line [then] it is parsed, [else stop]."""
    log_path = tmp_path / "engine.log"
    log_path.write_text(
        "[OK] opendj engine 1.0.0 boot_id=abc-123 contract_rev=x data_dir=/d http://127.0.0.1:1\n",
        encoding="utf-8",
    )
    assert _logged_boot_id(log_path) == "abc-123"
    log_path.write_text("", encoding="utf-8")
    assert _logged_boot_id(log_path) is None


def test_health_from_another_process_on_the_port_is_not_this_engine(tmp_path: Path) -> None:
    """[if] health boot_id does not match the log [then] not this engine, [else stop]."""

    class _Impostor(http.server.BaseHTTPRequestHandler):
        boot_id = "someone-else"
        raw: bytes | None = None

        def do_GET(self) -> None:
            body = self.raw if self.raw is not None else json.dumps({"status": "ok", "boot_id": self.boot_id}).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Impostor)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        log_path = tmp_path / "engine.log"
        log_path.write_text(
            "[OK] opendj engine 1.0.0 boot_id=mine contract_rev=x data_dir=/d http://127.0.0.1:1\n",
            encoding="utf-8",
        )
        port = int(server.server_address[1])
        spawned = _SpawnedEngine(
            origin=f"http://127.0.0.1:{port}",
            proc=sleeper,
            log_path=log_path,
            port=port,
        )
        assert _answers_health(spawned) is False
        _Impostor.boot_id = "mine"
        assert _answers_health(spawned) is True
        _Impostor.boot_id = "mine"
        _Impostor.raw = b"<html>not json</html>"
        assert _answers_health(spawned) is False
        _Impostor.raw = None
        log_path.write_text("", encoding="utf-8")
        assert _answers_health(spawned) is False

        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        dead_spawned = _SpawnedEngine(
            origin=f"http://127.0.0.1:{port}",
            proc=dead,
            log_path=log_path,
            port=port,
        )
        log_path.write_text(
            "[OK] opendj engine 1.0.0 boot_id=mine contract_rev=x data_dir=/d http://127.0.0.1:1\n",
            encoding="utf-8",
        )
        with pytest.raises(AssertionError, match="engine exited"):
            _answers_health(dead_spawned)
    finally:
        sleeper.terminate()
        sleeper.wait(timeout=10)
        server.shutdown()


def test_only_a_bind_collision_counts_as_a_lost_port_race(tmp_path: Path) -> None:
    """[if] bind collision is on one line with the endpoint [then] lost race, [else stop]."""
    port = 43210
    log_path = tmp_path / "engine.log"
    log_path.write_text(f"OSError: Address already in use: ('127.0.0.1', {port})\n", encoding="utf-8")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    spawned = _SpawnedEngine(
        origin=f"http://127.0.0.1:{port}",
        proc=dead,
        log_path=log_path,
        port=port,
    )
    assert _lost_port_race(spawned)

    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        live_spawned = _SpawnedEngine(
            origin=f"http://127.0.0.1:{port}",
            proc=live,
            log_path=log_path,
            port=port,
        )
        assert not _lost_port_race(live_spawned)
    finally:
        live.terminate()
        live.wait(timeout=10)

    log_path.write_text("ValueError: boom\n", encoding="utf-8")
    assert not _lost_port_race(spawned)

    log_path.write_text(
        f"Address already in use\nbind failed on ('127.0.0.1', {port})\n",
        encoding="utf-8",
    )
    assert not _lost_port_race(spawned)


def test_a_job_404_names_the_responding_server(tmp_path: Path) -> None:
    """[if] GET jobs returns 404 [then] fail with unknown server, [else stop]."""
    job_id = "job-deadbeef"

    class _Impostor(http.server.BaseHTTPRequestHandler):
        job_status: int = 404
        job_body: bytes | None = None

        def do_GET(self) -> None:
            if self.path.startswith("/api/v1/jobs/"):
                self.send_response(self.job_status)
                self.send_header("content-type", "application/json")
                self.end_headers()
                body = self.job_body or b'{"detail":"not found"}'
                self.wfile.write(body)
                return
            if self.path == "/api/v1/health":
                body = json.dumps({"status": "ok", "boot_id": "impostor"}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Impostor)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        port = int(server.server_address[1])
        log_path = tmp_path / "engine.log"
        log_path.write_text("", encoding="utf-8")
        spawned = _SpawnedEngine(
            origin=f"http://127.0.0.1:{port}",
            proc=sleeper,
            log_path=log_path,
            port=port,
        )
        base = f"http://127.0.0.1:{port}/api/v1"
        with pytest.raises(AssertionError, match="unknown to the responding server") as exc_info:
            _own_job(spawned, base, job_id)
        message = str(exc_info.value)
        assert job_id in message
        assert "engine.poll()" in message

        _Impostor.job_status = 200
        _Impostor.job_body = json.dumps({"id": job_id, "status": "running"}).encode()
        row = _own_job(spawned, base, job_id)
        assert row["id"] == job_id
        assert row["status"] == "running"
    finally:
        sleeper.terminate()
        sleeper.wait(timeout=10)
        server.shutdown()


def test_wait_for_timeout_uses_structured_probe_not_none() -> None:
    """[if] a 360 s wait expires [then] last probe is structured, not None, [else stop]."""

    def probe() -> None:
        return None

    snapshot = {
        "engine_poll": None,
        "coverage_state": "paused_playing",
        "queue": [],
        "child_pids": [],
    }

    with pytest.raises(AssertionError, match="last probe:") as exc_info:
        _wait_for("probe", 0.05, probe, sleep_s=0.01, timeout_probe=lambda: snapshot)
    message = str(exc_info.value)
    assert "last probe: None" not in message
    assert "coverage_state" in message
    assert "engine_poll" in message
    assert "child_pids" in message


def test_wait_for_success_skips_timeout_probe() -> None:
    """[if] the wait succeeds within budget [then] timeout_probe is not called, [else stop]."""
    calls: list[str] = []

    def probe() -> str:
        return "ok"

    _wait_for(
        "probe",
        1.0,
        probe,
        sleep_s=0.01,
        timeout_probe=lambda: calls.append("nope") or {},
    )
    assert calls == []


def test_timeout_probe_names_worker_pid_and_log_tail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a forked python worker is still alive [then] failure names pid and log tail, [else stop]."""
    worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    log_path = tmp_path / "engine.log"
    log_path.write_text(("x" * 2500) + "tail-marker", encoding="utf-8")
    spawned = _SpawnedEngine(
        origin="http://127.0.0.1:1",
        proc=parent,
        log_path=log_path,
        port=1,
    )
    monkeypatch.setattr(
        "tests.health_lights.test_ahead_analysis_live_engine._http",
        lambda *_a, **_k: {"state": "idle"},
    )
    monkeypatch.setattr(
        "tests.health_lights.test_ahead_analysis_live_engine._python_worker_pids",
        lambda _pid: [worker.pid],
    )
    try:
        probe = _live_engine_timeout_probe(
            spawned,
            base="http://127.0.0.1:1/api/v1",
            db=tmp_path / "missing.db",
            next_up="next-1",
        )
        assert probe["child_pids"] == [worker.pid]
        assert "engine_log_tail" in probe
        assert "tail-marker" in probe["engine_log_tail"]
    finally:
        worker.terminate()
        worker.wait(timeout=10)
        parent.terminate()
        parent.wait(timeout=10)


def test_timeout_probe_includes_while_playing_beatgrid_last_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] last_job is while_playing beatgrid for next-up [then] dump includes it, [else stop]."""
    job = {
        "lane": "beatgrid",
        "while_playing": True,
        "ids": ["next-1"],
        "errors": {},
    }
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    log_path = tmp_path / "engine.log"
    log_path.write_text("", encoding="utf-8")
    spawned = _SpawnedEngine(
        origin="http://127.0.0.1:1",
        proc=sleeper,
        log_path=log_path,
        port=1,
    )
    monkeypatch.setattr(
        "tests.health_lights.test_ahead_analysis_live_engine._http",
        lambda *_a, **_k: {"state": "paused_playing", "last_job": job},
    )
    monkeypatch.setattr(
        "tests.health_lights.test_ahead_analysis_live_engine._python_worker_pids",
        lambda _pid: [],
    )
    try:
        probe = _live_engine_timeout_probe(
            spawned,
            base="http://127.0.0.1:1/api/v1",
            db=tmp_path / "missing.db",
            next_up="next-1",
        )
        assert probe.get("last_job") == job
        assert probe["coverage_state"] == "paused_playing"
    finally:
        sleeper.terminate()
        sleeper.wait(timeout=10)


def test_python_worker_pids_lists_live_python_descendants() -> None:
    """[if] a live python grandchild exists [then] _python_worker_pids names it, [else stop]."""
    marker = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "print(child.pid, flush=True)\n"
                "time.sleep(60)\n"
            ),
        ],
        text=True,
        stdout=subprocess.PIPE,
    )
    assert marker.stdout is not None
    child_line = marker.stdout.readline().strip()
    child_pid = int(child_line)
    try:
        live = _python_worker_pids(marker.pid)
        assert child_pid in live
    finally:
        marker.terminate()
        marker.wait(timeout=10)
