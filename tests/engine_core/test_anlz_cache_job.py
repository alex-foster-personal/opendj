"""``anlz.cache_rebuild`` job kind: enqueue, worker, and cache writes.

[if] POST enqueues anlz.cache_rebuild with a valid payload [then] a queued job is persisted, [else stop].
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sqlite3
import struct
import subprocess
import sys
import wave
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from types import SimpleNamespace

from apps.analysis import anlz_cache_job
from apps.webui.server.rb_vendor_pkg import anlz_cache_rebuild
from apps.engine_core.jobs.api import router

API = "/api/v1/jobs"
from apps.engine_core.jobs.runner import (
    JobRunner,
    register_reconcile,
    register_worker,
    unregister_worker,
)
from apps.engine_core.jobs.store import JobStore
from tests.sync.usb.anlz_bytes import grid, pmai, pqtz

pytestmark = pytest.mark.requirement("ANLZ-12087")

_OK_WORKER = "import json; print(json.dumps({'progress': 1.0, 'message': 'ok'}), flush=True)"


def _library(tmp: Path) -> tuple[Path, str]:
    data = tmp / "lib" / "data"
    audio = tmp / "lib" / "music" / "a.wav"
    audio.parent.mkdir(parents=True)
    data.mkdir(parents=True)
    with wave.open(str(audio), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"".join(struct.pack("<h", 8000 if (i // 50) % 2 else -8000) for i in range(44100)))
    env = {**os.environ, "MDT_DATA_DIR": str(data)}
    cli = [sys.executable, "-m", "apps.shared.state.cli"]
    subprocess.run([*cli, "init"], check=True, cwd=Path(__file__).resolve().parents[2], env=env, capture_output=True)
    subprocess.run(
        [*cli, "ingest-folder", "--root", str(audio.parent), "--write"],
        check=True,
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        capture_output=True,
    )
    con = sqlite3.connect(data / "state" / "state.db")
    rows = con.execute("SELECT stable_id FROM tracks WHERE deleted_at IS NULL").fetchall()
    con.close()
    assert len(rows) == 1
    return data, str(rows[0][0])


def _rekordbox_mapped(tmp: Path) -> tuple[Path, str]:
    data, sid = _library(tmp)
    adp = "/PIONEER/USBANLZ/ab1/0000-1111/ANLZ0000.DAT"
    share = tmp / "silver-crate" / "pioneer-share"
    dat = share / adp.lstrip("/")
    dat.parent.mkdir(parents=True)
    dat.write_bytes(pmai(pqtz(grid(500, 120.0, 8))))
    os.utime(dat, (1_700_000_000, 1_700_000_000))
    con = sqlite3.connect(data / "master.plain.db")
    con.execute("CREATE TABLE djmdGenre (ID TEXT, Name TEXT, rb_local_deleted INTEGER)")
    con.execute(
        "CREATE TABLE djmdContent (ID TEXT, FolderPath TEXT, ImagePath TEXT, "
        "AnalysisDataPath TEXT, Length INTEGER, Commnt TEXT, GenreID TEXT, rb_local_deleted INTEGER)"
    )
    con.execute(
        "CREATE TABLE djmdCue (ID TEXT, ContentID TEXT, Kind INTEGER, InMsec INTEGER, "
        "InFrame INTEGER, InMpegFrame INTEGER, InMpegAbs INTEGER, OutMsec INTEGER, "
        "OutFrame INTEGER, ActiveLoop INTEGER, BeatLoopSize INTEGER, "
        "ColorTableIndex INTEGER, Comment TEXT, updated_at TEXT, rb_local_deleted INTEGER)"
    )
    con.execute(
        "INSERT INTO djmdContent VALUES ('77', ?, '', ?, 1, '', NULL, 0)",
        (str(tmp / "lib" / "music" / "a.wav"), adp),
    )
    con.commit()
    con.close()
    con = sqlite3.connect(data / "state" / "state.db")
    con.execute(
        "INSERT INTO track_vendor_ids (stable_id, vendor, vendor_id) VALUES (?, 'rekordbox', '77')",
        (sid,),
    )
    con.commit()
    con.close()
    return data, sid


@pytest.fixture
def kind() -> Iterator[None]:
    register_worker(anlz_cache_job.JOB_KIND, anlz_cache_job.build_argv)
    register_worker("anlz.cache_rebuild-test-ok", lambda _p: [sys.executable, "-c", _OK_WORKER])
    register_reconcile(anlz_cache_job.JOB_KIND, anlz_cache_rebuild.reconcile_from_disk)
    yield
    unregister_worker(anlz_cache_job.JOB_KIND)
    unregister_worker("anlz.cache_rebuild-test-ok")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[JobStore]:
    opened = JobStore(tmp_path / "jobs.db", boot_id="boot-anlz", owner_pid=os.getpid())
    opened.recover()
    yield opened
    opened.close()


@pytest.fixture
def api_client(store: JobStore, tmp_path: Path) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.jobs_store = store
    app.state.jobs_runner = JobRunner(store, poll_s=0.05)
    app.state.engine_cfg = SimpleNamespace(data_dir=tmp_path / "data")
    with TestClient(app) as client:
        yield client


def test_post_enqueue_persists_queued_row(api_client: TestClient, store: JobStore, tmp_path: Path, kind: None) -> None:
    """[if] POST enqueues anlz.cache_rebuild with a valid payload [then] a queued job is persisted, [else stop]."""
    data, sid = _rekordbox_mapped(tmp_path)
    response = api_client.post(
        API,
        json={
            "kind": anlz_cache_job.JOB_KIND,
            "payload": {
                "data_dir": str(data),
                "points": 200,
                "stable_ids": [sid],
            },
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["kind"] == anlz_cache_job.JOB_KIND
    assert body["status"] == "queued"
    assert body["payload"]["stable_ids"] == [sid]
    listed = api_client.get(API).json()
    assert any(row["id"] == body["id"] for row in listed)


def test_active_rebuild_refuses_duplicate_enqueue(api_client: TestClient, tmp_path: Path, kind: None) -> None:
    """[if] an active anlz.cache_rebuild covers the same targets [then] POST refuses with 409, [else stop]."""
    data, sid = _rekordbox_mapped(tmp_path)
    payload = {"data_dir": str(data), "points": 200, "stable_ids": [sid]}
    first = api_client.post(API, json={"kind": anlz_cache_job.JOB_KIND, "payload": payload})
    assert first.status_code == 201
    second = api_client.post(API, json={"kind": anlz_cache_job.JOB_KIND, "payload": payload})
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "anlz_job_active"


@pytest.mark.skip(reason="#12245: worker job ends failed on CI runners, passes locally")
def test_worker_finishes_and_writes_schema_cache(
    store: JobStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the anlz.cache_rebuild worker finishes [then] cache files carry the current schema, [else stop]."""
    data, sid = _rekordbox_mapped(tmp_path)
    crate_root = str((tmp_path / "silver-crate").resolve())
    payload = {
        "data_dir": str(data),
        "points": 200,
        "stable_ids": [sid],
        "mdt_crate_root": crate_root,
    }
    job = store.enqueue(anlz_cache_job.JOB_KIND, payload=payload)
    register_worker(anlz_cache_job.JOB_KIND, anlz_cache_job.build_argv)
    register_reconcile(anlz_cache_job.JOB_KIND, anlz_cache_rebuild.reconcile_from_disk)

    async def _drive() -> dict:
        runner = JobRunner(store, poll_s=0.05)
        await runner.start()
        try:
            for _ in range(200):
                row = store.get(job["id"])
                if row["status"] in {"succeeded", "failed", "cancelled", "unknown"}:
                    return row
                await asyncio.sleep(0.05)
            raise AssertionError("job never reached terminal state")
        finally:
            await runner.stop()
            unregister_worker(anlz_cache_job.JOB_KIND)

    terminal = asyncio.run(_drive())
    assert terminal["status"] == "succeeded"
    cache_path = data / "state" / "anlz-cache" / f"{sid}.json"
    assert cache_path.is_file()
    envelope = json.loads(cache_path.read_text(encoding="utf-8"))
    from apps.adapters.rekordbox import config

    assert envelope["schema"] == config.ANLZ_CACHE_SCHEMA
    assert envelope["points"] == 200


def test_job_and_worker_modules_import_no_torch_or_demucs() -> None:
    """[if] anlz cache rebuild modules load [then] torch and demucs stay absent, [else stop]."""
    for name in ("torch", "demucs"):
        sys.modules.pop(name, None)
    importlib.reload(anlz_cache_job)
    assert "torch" not in sys.modules
    assert "demucs" not in sys.modules


@pytest.mark.requirement("ANLZ-12155")
def test_bulk_target_list_travels_by_file_not_argv(tmp_path: Path) -> None:
    """[if] a rebuild names thousands of tracks [then] argv stays short and the worker reads them from a file, [else stop]."""
    data = tmp_path / "data"
    data.mkdir()
    ids = [f"sid-{n:05d}-{'x' * 32}" for n in range(4000)]
    argv = anlz_cache_job.build_argv({"data_dir": str(data), "points": 200, "stable_ids": ids})
    assert "--payload" not in argv
    assert max(len(arg) for arg in argv) < 4096
    payload_file = Path(argv[argv.index("--payload-file") + 1])
    assert payload_file.parent == data / "state" / anlz_cache_job.PAYLOAD_DIR_NAME
    assert json.loads(payload_file.read_text(encoding="utf-8"))["stable_ids"] == sorted(ids)


@pytest.mark.requirement("ANLZ-12155")
def test_worker_script_ships_in_the_desktop_payload() -> None:
    """[if] the installed app runs an anlz rebuild [then] its worker script is in the payload manifest, [else stop]."""
    from apps.stems.worker_launch import PAYLOAD_WORKER_SCRIPTS

    assert anlz_cache_job.WORKER_SCRIPT in PAYLOAD_WORKER_SCRIPTS


@pytest.mark.requirement("ANLZ-12155")
def test_reconcile_of_another_library_leaves_daemon_config_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] reconcile checks a job for another library [then] daemon rekordbox paths stay bound to the served library, [else stop]."""
    from apps.adapters.rekordbox import config

    data, sid = _rekordbox_mapped(tmp_path)
    dat = tmp_path / "silver-crate" / "pioneer-share" / "PIONEER/USBANLZ/ab1/0000-1111/ANLZ0000.DAT"
    monkeypatch.setattr(anlz_cache_rebuild, "resolve_asset_path", lambda _p: SimpleNamespace(resolved=dat))
    served = config.DATA_DIR, config.STATE_DB, config.MASTER_PLAIN_DB, config.ANLZ_CACHE_DIR
    job = {"payload": {"data_dir": str(data), "points": 200, "stable_ids": [sid]}}

    assert anlz_cache_rebuild.reconcile_from_disk(job) == "failed"
    cache = data / "state" / "anlz-cache" / f"{sid}.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(
        json.dumps(
            {
                "schema": config.ANLZ_CACHE_SCHEMA,
                "anlz_mtime": dat.stat().st_mtime,
                "points": 200,
                "payload": {},
            }
        ),
        encoding="utf-8",
    )
    assert anlz_cache_rebuild.reconcile_from_disk(job) == "succeeded"
    assert (config.DATA_DIR, config.STATE_DB, config.MASTER_PLAIN_DB, config.ANLZ_CACHE_DIR) == served
