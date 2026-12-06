"""bundle_unchanged covers what a person does: launch, quit, relaunch, quit, jobs, quit.

The 1.0.0-alpha.3 second build passed bundle_unchanged with one launch and
then wrote 20 .pyc files into its signed bundle on the RELAUNCH (the Electron
engine-lock probe, #17253), which only runs when the last quit left its lock
file. These tests drive check_bundle_unchanged's steps with the launches
stubbed and the bundle listing faked.

[if] the app writes into its bundle on a relaunch or while a job runs after one [then] bundle_unchanged FAILs naming that step, [else stop].
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts import app_acceptance as acc

pytestmark = pytest.mark.requirement("INSTALL-17254")

PYC = "Contents/Resources/payload/runtime/lib/python3.11/__pycache__/re.cpython-311.pyc"
BASE = {"Contents/Info.plist": ("file", 10, 1)}


def _run(tmp_path: Path) -> Any:
    shell = SimpleNamespace(app=tmp_path / "Open DJ.app")
    return SimpleNamespace(
        shell=shell, bundle_before=dict(BASE), bundle_seal_before=True, relaunch_lock_present=[], engine=None
    )


def _stub(
    monkeypatch: pytest.MonkeyPatch,
    *,
    write_on: str | None,
    seal_breaks_on: str | None = None,
    boot_error: str | None = None,
    jobs_problem: str | None = None,
) -> list[str]:
    """Fake launches; the bundle gains a .pyc when the named event happens."""
    events: list[str] = []
    state = {"files": dict(BASE), "seal": True}

    def happen(event: str) -> None:
        events.append(event)
        if event == write_on:
            state["files"][PYC] = ("file", 600, 2)
        if event == seal_breaks_on:
            state["seal"] = False

    monkeypatch.setattr(acc, "_relaunch", lambda _r: (happen("relaunch"), boot_error)[1])
    monkeypatch.setattr(acc, "_quit_and_wait", lambda _r: (happen("quit"), None)[1])
    monkeypatch.setattr(acc, "_jobs_after_relaunch", lambda _r, _s: (happen("jobs"), jobs_problem)[1])
    monkeypatch.setattr(acc, "bundle_file_list", lambda _app: dict(state["files"]))
    monkeypatch.setattr(acc, "bundle_seal_ok", lambda _app: (state["seal"], "" if state["seal"] else "invalid"))
    return events


def test_an_untouched_bundle_passes_after_two_relaunches_and_jobs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events = _stub(monkeypatch, write_on=None)
    check = acc.check_bundle_unchanged(_run(tmp_path))
    assert check.verdict == acc.PASS, check.summary
    assert events == ["relaunch", "quit", "relaunch", "jobs", "quit"]
    labels = [s["step"] for s in check.numbers["steps"]]
    assert labels == [
        "first launch, quit",
        "relaunch (running)",
        "relaunch, quit",
        "relaunch, stems + analysis jobs (running)",
        "relaunch, stems + analysis jobs (jobs ended)",
        "relaunch, stems + analysis jobs, quit",
    ]


def test_bytecode_written_on_relaunch_fails_naming_the_step(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The alpha.3 second build: clean after one launch, 20 .pyc after the relaunch."""
    _stub(monkeypatch, write_on="relaunch")
    check = acc.check_bundle_unchanged(_run(tmp_path))
    assert check.verdict == acc.FAIL
    assert check.numbers["steps"][0]["problem"] is None
    assert "after relaunch (running)" in check.summary
    assert "re.cpython-311.pyc" in check.summary


def test_bytecode_written_by_a_job_after_relaunch_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub(monkeypatch, write_on="jobs")
    check = acc.check_bundle_unchanged(_run(tmp_path))
    assert check.verdict == acc.FAIL
    assert "after relaunch, stems + analysis jobs (jobs ended)" in check.summary


def test_a_seal_broken_at_the_last_quit_fails(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    events = _stub(monkeypatch, write_on=None, seal_breaks_on="quit")
    check = acc.check_bundle_unchanged(_run(tmp_path))
    assert events[1] == "quit"
    assert check.verdict == acc.FAIL
    assert "signature" in check.summary


def test_a_relaunch_that_does_not_boot_is_unknown_not_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub(monkeypatch, write_on=None, boot_error="no .engine.lock")
    check = acc.check_bundle_unchanged(_run(tmp_path))
    assert check.verdict == acc.UNKNOWN
    assert "relaunch did not boot" in check.summary


def test_jobs_that_did_no_work_are_unknown_not_pass(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _stub(monkeypatch, write_on=None, jobs_problem="stems state 'skipped'")
    check = acc.check_bundle_unchanged(_run(tmp_path))
    assert check.verdict == acc.UNKNOWN
    assert "skipped" in check.summary


def test_relaunch_waits_for_a_new_engine_pid_over_the_stale_lock(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The last quit leaves .engine.lock naming the old engine; its port must not be used."""
    reads = iter([(111, 5000), (111, 5000), (222, 6000)])
    current = {"pid": 111, "port": 5000}

    def advance() -> None:
        pid, port = next(reads, (222, 6000))
        current.update(pid=pid, port=port)

    class Shell:
        executable = tmp_path / "Open DJ"

        def launch(self, _env: dict[str, str]) -> None:
            pass

        def engine_pid(self, _home: Path) -> int:
            advance()
            return current["pid"]

        def engine_port(self, _home: Path) -> int:
            return current["port"]

    ports: list[int] = []

    class FakeEngine:
        def __init__(self, port: int) -> None:
            ports.append(port)

        def call(self, *_a: Any, **_k: Any) -> tuple[int, Any, dict[str, str]]:
            return 200, {}, {}

    monkeypatch.setattr(acc, "refuse_unisolated_launch", lambda *_a: None)
    monkeypatch.setattr(acc, "Engine", FakeEngine)
    monkeypatch.setattr(acc, "_ps", lambda: [])
    monkeypatch.setattr(acc, "_poll", lambda fn, *_a, **_k: next(v for v in iter(fn, object()) if v))
    run = SimpleNamespace(
        shell=Shell(),
        home=tmp_path,
        env={},
        account_home=tmp_path,
        fixture=None,
        pids_before_launch=set(),
        launched_at=0.0,
    )
    acc._boot(run, stale_engine_pid=111)
    assert ports == [6000]
