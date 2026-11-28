"""SETUP-24 (issue #12529): dismissing the wizard early, driven through ``opendj api``.

test_onboarding_headless_parity.py walks the full first run in wizard order and
dismisses only after the import lands. This pins the other way out: an agent
that skips setup before any required step finishes, over the shipped
``opendj api`` client against the real setup router on a real socket.

Single-line intent:
  - [if] a fresh status does not ask for the wizard before any detection [then] fail, [else stop].
  - [if] an early dismiss does not stick or queues a job [then] fail, [else stop].
"""

from __future__ import annotations

import json
import os
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI

from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.setup.api import router
from apps.opendj_cli import EXIT_OK, api_cli
from apps.webui.port_config import BACKEND_ENV, FRONTEND_ENV
from tests.engine_core.conftest import build_identity
from tests.engine_core.test_onboarding_headless_parity import Answer, _free_port
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("SETUP-24")

SETUP = "/api/v1/setup"


@dataclass(frozen=True)
class SetupEngine:
    port: int
    store: JobStore


@pytest.fixture
def setup_engine(tmp_path: Path) -> Iterator[SetupEngine]:
    """The real setup router over a fresh data dir, an installed identity and a real JobStore."""
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    store = JobStore(tmp_path / "jobs.db", boot_id="boot-setup-cli", owner_pid=os.getpid())
    store.recover()
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.engine_cfg = EngineConfig(data_dir=data_dir)
    app.state.jobs_store = store
    app.state.build_identity = build_identity("payload")

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the setup router", sockets=[listener]
    )
    try:
        yield SetupEngine(port=port, store=store)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        store.close()


def _api(engine: SetupEngine, capsys: pytest.CaptureFixture[str], *argv: str) -> Answer:
    """One ``opendj api`` call against the setup engine; the body parsed as JSON."""
    capsys.readouterr()
    exit_code = api_cli.run(
        list(argv),
        environ={BACKEND_ENV: str(engine.port), FRONTEND_ENV: str(_free_port())},
    )
    out, err = capsys.readouterr()
    text = out if exit_code == EXIT_OK else err
    return Answer(exit_code, json.loads(text) if text.strip() else None)


def test_an_early_dismiss_sticks_and_queues_nothing(
    setup_engine: SetupEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Skip setup before detection or import: it sticks and queues no job."""
    status = _api(setup_engine, capsys, "GET", f"{SETUP}/status")
    assert status.exit_code == EXIT_OK, status
    assert status.body["library_empty"] is True
    assert status.body["should_show_wizard"] is True, status.body
    assert status.body["last_import"] is None, status.body

    dismissed = _api(
        setup_engine,
        capsys,
        "POST",
        f"{SETUP}/dismiss",
        "--json",
        json.dumps({"dismissed": True}),
    )
    assert dismissed.exit_code == EXIT_OK, dismissed
    assert dismissed.body["dismissed"] is True
    assert dismissed.body["should_show_wizard"] is False, dismissed.body

    after = _api(setup_engine, capsys, "GET", f"{SETUP}/status").body
    assert after["dismissed"] is True and after["should_show_wizard"] is False, after
    assert after["library_empty"] is True and after["last_import"] is None, after
    assert setup_engine.store.list() == [], "an early dismiss must not queue a job"
