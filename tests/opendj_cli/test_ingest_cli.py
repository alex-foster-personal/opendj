"""[if] opendj ingest stage against a running engine breaks SYNCEXPORT-12216 [then] fail, [else stop].

SYNCEXPORT-12216: stage upload, relay route refusal, refresh parity with ingest drop modal.
"""

from __future__ import annotations

import json
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.api_cli import exit_for_status
from apps.opendj_cli.ingest_cli import should_start_refresh
from apps.shared.fingerprints import ChromaprintMissing
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.routes import ingest as ingest_mod
from apps.webui.server.routes import ingest_upload as ingest_upload_mod
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.waits import start_uvicorn_in_thread

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "phase7-dedup"

pytestmark = pytest.mark.requirement("SYNCEXPORT-12216")


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    data_dir = tmp_path / "data"
    state_path = data_dir / "state" / "state.db"
    state_db.open_rw(state_path).close()
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    monkeypatch.setattr(ingest_mod, "CONFIG_PATH", tmp_path / "ingest-config.json")
    monkeypatch.setattr(ingest_mod, "INGEST_INBOX", tmp_path / "_ingest")
    monkeypatch.setattr(ingest_mod, "open_ro", lambda: sqlite3.connect(state_path))
    monkeypatch.setattr(ingest_upload_mod, "_duration_s", lambda _p: 120.0)
    monkeypatch.setattr(
        ingest_upload_mod,
        "compute",
        lambda _p: (_ for _ in ()).throw(ChromaprintMissing()),
    )
    ingest_mod._JOBS.current = None
    ingest_mod._JOBS.last_unmapped = None

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        enable_cors=False,
        state_db_path=str(state_path),
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    _add_test_health_route(app, "test-boot")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    lock_path = tmp_path / ".engine.lock"
    lock_path.write_text(
        json.dumps(
            {
                "pid": 4242,
                "role": "opendj-engine",
                "host": "127.0.0.1",
                "port": port,
                "boot_id": "test-boot",
            }
        ),
        encoding="utf-8",
    )
    config = httpx.put(
        f"http://127.0.0.1:{port}/api/v1/ingest/config",
        json={"enabled": {"analysis": True, "stems": False, "vocals": False}},
        timeout=15.0,
    )
    assert config.status_code == 200, config.text
    try:
        yield Engine(base_url=f"http://127.0.0.1:{port}", port=port, lock_path=lock_path, app=app)
    finally:
        server.should_exit = True
        thread.join(timeout=0.5)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=10)


def test_stage_uploads_and_starts_refresh(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a supported path is staged [then] upload and refresh JSON are printed, [else stop]."""
    src = FIXTURES / "src-128.mp3"
    code = main(
        [
            "--lock",
            str(engine.lock_path),
            "--json",
            "ingest",
            "stage",
            str(src),
            "--batch",
            "cli-batch",
        ]
    )
    assert code == EXIT_CONFIRMED
    payload = json.loads(capsys.readouterr().out)
    upload = payload["upload"]
    assert upload["batch"] == "cli-batch"
    assert upload["dest_dir"]
    assert upload["results"][0]["verdict"] == "new"
    refresh = payload["refresh"]
    assert refresh["running"] is True
    assert refresh.get("phase") is not None


def test_stage_relays_route_refusal(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the ingest route rejects a batch name [then] stderr carries the refusal, [else stop]."""
    src = FIXTURES / "src-128.mp3"
    code = main(
        [
            "--lock",
            str(engine.lock_path),
            "ingest",
            "stage",
            str(src),
            "--batch",
            "../evil",
        ]
    )
    assert code == exit_for_status(422)
    err = capsys.readouterr().err
    assert "detail" in err


def test_should_start_refresh_skips_possible_duplicate() -> None:
    """[if] upload still has possible duplicates [then] refresh must not run, [else stop]."""
    assert (
        should_start_refresh(
            {"results": [{"verdict": "possible_duplicate"}, {"verdict": "new"}]},
            no_refresh=False,
        )
        is False
    )
    assert should_start_refresh({"results": [{"verdict": "new"}]}, no_refresh=False) is True
    assert should_start_refresh({"results": [{"verdict": "new"}]}, no_refresh=True) is False
    assert should_start_refresh({"results": [{"verdict": "skipped_duplicate"}]}, no_refresh=False) is False


def test_stage_no_audio_paths_fails_before_engine(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """[if] paths contain no audio [then] the CLI refuses locally, [else stop]."""
    empty = tmp_path / "notes.txt"
    empty.write_text("hello", encoding="utf-8")
    code = main(["ingest", "stage", str(empty)])
    assert code == EXIT_FAILED
    err = capsys.readouterr().err
    assert "no audio" in err.lower()


@pytest.mark.requirement("LIBRARY-HYGIENE-13102")
def test_stage_dry_run_lists_files_without_engine(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """[if] a dry run stages a supported file [then] it lists the plan with no engine, [else stop]."""
    missing_lock = tmp_path / "no-engine.lock"
    src = FIXTURES / "src-128.mp3"
    code = main(
        ["--lock", str(missing_lock), "--json", "ingest", "stage", str(src), "--batch", "dry-batch", "--dry-run"]
    )
    assert code == EXIT_CONFIRMED
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "dry_run": True,
        "batch": "dry-batch",
        "files": [{"filename": "src-128.mp3", "path": str(src.resolve())}],
    }


@pytest.mark.requirement("LIBRARY-HYGIENE-13102")
def test_stage_dry_run_still_refuses_unsupported_source(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """[if] a dry run names only non-audio paths [then] the CLI refuses locally, [else stop]."""
    notes = tmp_path / "notes.txt"
    notes.write_text("hello", encoding="utf-8")
    code = main(["ingest", "stage", str(notes), "--dry-run"])
    assert code == EXIT_FAILED
    assert "no audio" in capsys.readouterr().err.lower()
