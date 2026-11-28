"""`electron-dev --timings PATH` records startup readiness and shell rebuilds (#15486, parent #9388).

main() runs with the backend, Vite, shell build and window seams faked: both
servers are "already up" and reused, the window is a sleeping stand-in, and the
CDP page waiter is replaced, so no server, browser or Electron starts.
"""

from __future__ import annotations

import json
import signal
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.electron_dev as dev
from scripts.perf import cdp_wait
from tests.scripts.electron_dev_helpers import _plan


@pytest.fixture(autouse=True)
def _keep_signal_handlers() -> Iterator[None]:
    """main()'s cleanup ignores SIGINT and SIGTERM; give the test run its handlers back."""
    saved = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    yield
    for sig, handler in saved.items():
        signal.signal(sig, handler)


def _fake_seams(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, list]:
    """Fake every seam main() reaches; one shell edit is seen, then the window closes."""
    seen: dict[str, list] = {"windows": [], "cdp": []}
    stamps = iter([frozenset({("a.ts", 1.0)}), frozenset({("a.ts", 2.0)})])

    def spawn(argv: list[str], *, service: str, env: dict[str, str], register) -> subprocess.Popen[bytes]:
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        seen["windows"].append(process)
        register(process)
        return process

    def stamp(_src: Path) -> frozenset[tuple[str, float]]:
        try:
            return next(stamps)
        except StopIteration:
            seen["windows"][-1].kill()  # the relaunched window closes: the run stops
            seen["windows"][-1].wait(10)
            return frozenset({("a.ts", 2.0)})

    def stop(process: subprocess.Popen[bytes], what: str) -> None:
        process.kill()
        process.wait(10)

    import apps.webui.port_config as port_config

    monkeypatch.setattr(port_config, "claim_ports", lambda: SimpleNamespace(backend=8400, frontend=9400))
    monkeypatch.setattr(dev, "_resolve", lambda command: command)
    monkeypatch.setattr(dev, "_answers", lambda url: True)
    monkeypatch.setattr(dev, "_backend_env", lambda *a, **k: {})
    monkeypatch.setattr(dev, "_refuse_unless_ours", lambda *a: None)
    monkeypatch.setattr(dev, "_expected_state_db", lambda: None)
    monkeypatch.setattr(dev, "_backend_state_db", lambda origin: None)
    monkeypatch.setattr(dev, "_health_db", lambda origin: None)
    monkeypatch.setattr(dev, "_electron_binary", lambda: "/opt/electron")
    monkeypatch.setattr(dev, "_find", lambda command: None)
    monkeypatch.setattr(dev, "plan_launch", lambda **kw: _plan(tmp_path))
    monkeypatch.setattr(dev, "_port_free", lambda port: True)
    monkeypatch.setattr(dev, "_build_shell", lambda *a: True)
    monkeypatch.setattr(dev, "_spawn", spawn)
    monkeypatch.setattr(dev, "_wait_for", lambda *a, **k: None)
    monkeypatch.setattr(dev, "_stop", stop)
    monkeypatch.setattr(dev, "shell_sources_stamp", stamp)
    monkeypatch.setattr(dev, "WATCH_POLL_S", 0.0)
    monkeypatch.setattr(cdp_wait, "page_ws_url", lambda origin: seen["cdp"].append(origin) or "ws://page")
    monkeypatch.setattr(cdp_wait, "wait_for_event", lambda ws, method, timeout_s: seen["cdp"].append(method) or {})
    return seen


def _cleanup(seen: dict[str, list]) -> None:
    for process in seen["windows"]:
        if process.poll() is None:
            process.kill()
            process.wait(10)


def test_timings_records_startup_events_in_order_then_a_rebuild(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] main() runs with --timings and one shell edit [then] the four startup events come in order, then one shell_rebuild, [else stop]."""
    seen = _fake_seams(monkeypatch, tmp_path)
    out = tmp_path / "out.jsonl"
    try:
        dev.main(["--timings", str(out)])
    finally:
        _cleanup(seen)
    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [line["event"] for line in lines] == [
        "backend_healthy",
        "vite_ready",
        "shell_built",
        "window_loaded",
        "shell_rebuild",
    ]
    ms = [line["ms"] for line in lines]
    assert ms == sorted(ms)
    assert isinstance(lines[-1]["rebuild_ms"], int)
    assert seen["cdp"] == ["http://127.0.0.1:" + str(_plan(tmp_path).cdp_port), "Page.loadEventFired"]


def test_without_timings_no_file_is_written_and_no_page_is_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] main() runs without --timings [then] no timings file is written and the CDP page is not waited for, [else stop]."""
    seen = _fake_seams(monkeypatch, tmp_path)
    try:
        dev.main([])
    finally:
        _cleanup(seen)
    assert list(tmp_path.rglob("*.jsonl")) == []
    assert seen["cdp"] == []


def test_timings_with_no_page_target_names_the_cdp_port_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] --timings is given and the CDP origin lists no page [then] the run exits naming OPENDJ_REMOTE_DEBUGGING_PORT, [else stop]."""
    seen = _fake_seams(monkeypatch, tmp_path)

    def no_page(origin: str) -> str:
        raise LookupError(f"no page target at {origin}")

    monkeypatch.setattr(cdp_wait, "page_ws_url", no_page)
    out = tmp_path / "out.jsonl"
    try:
        with pytest.raises(SystemExit, match="OPENDJ_REMOTE_DEBUGGING_PORT"):
            dev.main(["--timings", str(out)])
    finally:
        _cleanup(seen)
    events = [json.loads(line)["event"] for line in out.read_text(encoding="utf-8").splitlines()]
    assert "window_loaded" not in events
