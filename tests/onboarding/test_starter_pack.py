"""ONBOARD-17120: one-click starter pack, end to end against a local HTTP server.

- [if] a pack is installed from a local HTTP server [then] every track is in the library with the pack's analysis attached, [else stop].
- [if] the install finishes [then] one playlist named after the pack holds the tracks in manifest order, [else stop].
- [if] the install runs a second time [then] only the manifest is fetched and no track or playlist is duplicated, [else stop].
- [if] a served file's bytes do not match its manifest sha256 [then] the install refuses with sha_mismatch and imports nothing, [else stop].
- [if] a .part file already holds bytes [then] the download resumes with a Range request from that offset, [else stop].
- [if] the manifest host is unreachable [then] status reports the offline state and install refuses with offline, [else stop].
- [if] the manifest URL answers 404 [then] status reports not_published, distinct from offline, and install refuses with not_published, [else stop].
- [if] the same analysed inputs are built twice [then] the two packs are byte-identical, [else stop].
- [if] an audio file has no licence entry [then] the build refuses with licence_invalid, [else stop].

The fixture pack is built from repo test tracks with synthetic pre-v1 analysis
records (no analysis backend runs here), through the real builder and the real
folder ingest and analysis store.

-Claude
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from apps.onboarding.starter_pack import library
from apps.onboarding.starter_pack.build import build_pack
from apps.onboarding.starter_pack.install import install_starter_pack
from apps.onboarding.starter_pack.manifest import StarterPackError
from apps.onboarding.starter_pack.status import starter_pack_status

pytestmark = pytest.mark.requirement("ONBOARD-17120")

REPO = Path(__file__).resolve().parents[2]
SOURCE_TRACKS = REPO / "tests" / "fixtures" / "app-acceptance" / "library"
TRACK_NAMES = ("04-acceptance-kick-124.mp3", "05-acceptance-a-minor.mp3")
FIXTURE_BACKEND = "starter-fixture"


# ----------------------------------------------------------------- fixtures


def _licence(path: Path) -> Path:
    entry = {
        "title": "Fixture",
        "artist": "Open DJ tests",
        "licence": "CC BY 4.0",
        "licence_url": "https://creativecommons.org/licenses/by/4.0/",
        "source_url": "https://example.invalid/fixture",
        "attribution": "Fixture track by Open DJ tests, CC BY 4.0",
    }
    data = {
        "pack": {
            "id": "fixture-pack",
            "name": "Fixture Starter Pack",
            "version": "1",
            "description": "Two test tracks.",
        },
        "tracks": {name: {**entry, "title": name} for name in TRACK_NAMES},
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _record(bpm: float) -> dict[str, object]:
    from apps.analysis.record import AnalysisRecord

    record = AnalysisRecord(
        stable_id="",
        backend=FIXTURE_BACKEND,
        backend_version="1",
        analyzed_at=datetime(2026, 11, 28, tzinfo=UTC),
        duration_s=30.0,
        sample_rate=44100,
        bpm=bpm,
        bpm_confidence=0.9,
        key_camelot="8A",
        key_openkey="1m",
        key_confidence=0.8,
        energy=6,
    )
    return {"schema": "opendj.starter-pack.analysis/1", "records": [json.loads(record.to_json())]}


def _build(tmp: Path, name: str) -> Path:
    tracks = tmp / f"{name}-tracks"
    tracks.mkdir()
    for track in TRACK_NAMES:
        shutil.copy2(SOURCE_TRACKS / track, tracks / track)
    scratch = tmp / f"{name}-scratch"
    staged = scratch / "starter-pack-audio"
    staged.mkdir(parents=True)
    for track in TRACK_NAMES:
        shutil.copy2(tracks / track, staged / track)
    paths = [staged / t for t in TRACK_NAMES]
    mapping = library.ingest_audio(scratch, paths, actor="test")
    for index, path in enumerate(paths):
        library.attach_analysis(scratch, mapping[path], _record(120.0 + index))
    out = tmp / f"{name}-pack"
    build_pack(
        tracks_dir=tracks,
        licence_path=_licence(tmp / f"{name}-licence.json"),
        out_dir=out,
        scratch=scratch,
        analyse=False,
    )
    return out


class _Server:
    def __init__(self, root: Path) -> None:
        self.requests: list[tuple[str, str | None]] = []
        log = self.requests

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args: object, **kwargs: object) -> None:
                super().__init__(*args, directory=str(root), **kwargs)  # type: ignore[arg-type]

            def log_message(self, *_args: object) -> None:
                return

            def do_GET(self) -> None:
                log.append((self.path, self.headers.get("Range")))
                rng = self.headers.get("Range")
                target = root / self.path.lstrip("/")
                if rng is None or not target.is_file():
                    super().do_GET()
                    return
                start = int(rng.removeprefix("bytes=").split("-")[0])
                body = target.read_bytes()[start:]
                self.send_response(206)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/manifest.json"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[Path, _Server]]:
    pack = _build(tmp_path, "a")
    server = _Server(pack)
    yield pack, server
    server.close()


def _quiet(_progress: float, _message: str) -> None:
    return


def _library(data_dir: Path) -> sqlite3.Connection:
    return sqlite3.connect(library.state_db_path(data_dir))


# ----------------------------------------------------------------- tests


def test_install_end_to_end_attaches_analysis_and_creates_playlist(
    served: tuple[Path, _Server], tmp_path: Path
) -> None:
    _pack, server = served
    data_dir = tmp_path / "user-data"
    outcome = install_starter_pack(data_dir=data_dir, manifest_url=server.url, emit=_quiet)
    assert outcome.status == "installed"
    assert outcome.tracks == len(TRACK_NAMES)
    conn = _library(data_dir)
    rows = conn.execute(
        "SELECT stable_id, bpm FROM analysis WHERE backend = ? ORDER BY bpm", (FIXTURE_BACKEND,)
    ).fetchall()
    assert [sid for sid, _ in rows] == outcome.stable_ids, "every track carries the pack's analysis, no re-analysis"
    assert [bpm for _, bpm in rows] == [120.0, 121.0]
    playlists = conn.execute(
        "SELECT playlist_id, name FROM playlists WHERE deleted_at IS NULL AND name = ?", ("Fixture Starter Pack",)
    ).fetchall()
    assert len(playlists) == 1
    members = conn.execute(
        "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? AND deleted_at IS NULL ORDER BY position",
        (playlists[0][0],),
    ).fetchall()
    assert [m[0] for m in members] == outcome.stable_ids
    status = starter_pack_status(data_dir=data_dir, manifest_url=server.url)
    assert status["state"] == "installed"
    assert status["pack"]["tracks"][0]["licence"] == "CC BY 4.0"


def test_second_install_is_idempotent(served: tuple[Path, _Server], tmp_path: Path) -> None:
    _pack, server = served
    data_dir = tmp_path / "user-data"
    first = install_starter_pack(data_dir=data_dir, manifest_url=server.url, emit=_quiet)
    server.requests.clear()
    second = install_starter_pack(data_dir=data_dir, manifest_url=server.url, emit=_quiet)
    assert second.status == "already_installed"
    assert second.bytes_downloaded == 0
    assert [path for path, _ in server.requests] == ["/manifest.json"], "nothing but the manifest is fetched again"
    assert second.stable_ids == first.stable_ids
    conn = _library(data_dir)
    assert conn.execute("SELECT COUNT(*) FROM tracks WHERE deleted_at IS NULL").fetchone()[0] == len(TRACK_NAMES)
    assert conn.execute("SELECT COUNT(*) FROM playlists WHERE name = 'Fixture Starter Pack'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM playlist_memberships WHERE deleted_at IS NULL").fetchone()[0] == len(
        TRACK_NAMES
    )


def test_sha_mismatch_is_rejected_and_nothing_imported(served: tuple[Path, _Server], tmp_path: Path) -> None:
    pack, server = served
    victim = pack / "audio" / TRACK_NAMES[0]
    victim.write_bytes(b"X" + victim.read_bytes()[1:])
    data_dir = tmp_path / "user-data"
    with pytest.raises(StarterPackError) as caught:
        install_starter_pack(data_dir=data_dir, manifest_url=server.url, emit=_quiet)
    assert caught.value.code == "sha_mismatch"
    landed = data_dir / "starter-packs" / "fixture-pack" / "audio"
    assert not (landed / TRACK_NAMES[0]).exists() and not (landed / f"{TRACK_NAMES[0]}.part").exists()
    db = library.state_db_path(data_dir)
    assert not db.exists() or sqlite3.connect(db).execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 0


def test_partial_download_resumes_with_range(served: tuple[Path, _Server], tmp_path: Path) -> None:
    pack, server = served
    data_dir = tmp_path / "user-data"
    landed = data_dir / "starter-packs" / "fixture-pack" / "audio"
    landed.mkdir(parents=True)
    source = (pack / "audio" / TRACK_NAMES[0]).read_bytes()
    (landed / f"{TRACK_NAMES[0]}.part").write_bytes(source[:1000])
    outcome = install_starter_pack(data_dir=data_dir, manifest_url=server.url, emit=_quiet)
    assert outcome.status == "installed"
    assert (f"/audio/{TRACK_NAMES[0]}", "bytes=1000-") in server.requests
    assert (landed / TRACK_NAMES[0]).read_bytes() == source


def test_manifest_404_is_not_published_not_offline(served: tuple[Path, _Server], tmp_path: Path) -> None:
    _pack, server = served
    missing = server.url.replace("manifest.json", "no-such/manifest.json")
    status = starter_pack_status(data_dir=tmp_path, manifest_url=missing)
    assert status["state"] == "not_published"
    assert status["error"] == "not_published"
    assert status["pack"] is None
    with pytest.raises(StarterPackError) as caught:
        install_starter_pack(data_dir=tmp_path, manifest_url=missing, emit=_quiet)
    assert caught.value.code == "not_published"


def test_offline_is_a_state_not_a_crash(tmp_path: Path) -> None:
    status = starter_pack_status(data_dir=tmp_path, manifest_url="http://127.0.0.1:9/manifest.json")
    assert status["state"] == "offline"
    assert status["error"] == "offline"
    with pytest.raises(StarterPackError) as caught:
        install_starter_pack(data_dir=tmp_path, manifest_url="http://127.0.0.1:9/manifest.json", emit=_quiet)
    assert caught.value.code == "offline"


def test_build_is_reproducible(tmp_path: Path) -> None:
    first = _build(tmp_path, "one")
    second = _build(tmp_path, "two")
    files = sorted(p.relative_to(first) for p in first.rglob("*") if p.is_file())
    assert files == sorted(p.relative_to(second) for p in second.rglob("*") if p.is_file())
    for rel in files:
        assert (first / rel).read_bytes() == (second / rel).read_bytes(), f"{rel} differs between builds"


def test_build_refuses_unlicensed_audio(tmp_path: Path) -> None:
    tracks = tmp_path / "tracks"
    tracks.mkdir()
    for track in (*TRACK_NAMES, "01-acceptance-pulse.mp3"):
        shutil.copy2(SOURCE_TRACKS / track, tracks / track)
    with pytest.raises(StarterPackError) as caught:
        build_pack(
            tracks_dir=tracks, licence_path=_licence(tmp_path / "l.json"), out_dir=tmp_path / "out", analyse=False
        )
    assert caught.value.code == "licence_invalid"


def test_job_worker_emits_contract_lines_and_installs(
    served: tuple[Path, _Server], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.engine_core.setup.starter_pack_api import build_starter_pack_argv
    from apps.onboarding.starter_pack import worker

    _pack, server = served
    data_dir = tmp_path / "user-data"
    argv = build_starter_pack_argv({"data_dir": str(data_dir), "manifest_url": server.url})
    assert argv[1:3] == ["-m", "apps.onboarding.starter_pack.worker"]
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    assert worker.main(argv[3:]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines and all(set(line) == {"progress", "message"} for line in lines)
    assert lines[-1]["progress"] == 1.0 and "2 tracks" in lines[-1]["message"]
    with pytest.raises(Exception, match="absolute"):
        build_starter_pack_argv({"data_dir": "relative", "manifest_url": server.url})


def test_http_surface_status_and_idempotent_enqueue(
    served: tuple[Path, _Server], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from apps.engine_core.jobs.store import JobStore
    from apps.engine_core.setup.starter_pack_api import STARTER_PACK_KIND, router

    _pack, server = served
    monkeypatch.setenv("OPENDJ_STARTER_PACK_MANIFEST_URL", server.url)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.state.engine_cfg = SimpleNamespace(data_dir=str(tmp_path / "engine-data"))
    app.state.jobs_store = JobStore(tmp_path / "jobs.db", boot_id="starter-pack-test", owner_pid=os.getpid())
    client = TestClient(app)
    status = client.get("/api/v1/setup/starter-pack").json()
    assert status["state"] == "available" and status["manifest_url_source"] == "env"
    assert [t["licence"] for t in status["pack"]["tracks"]] == ["CC BY 4.0", "CC BY 4.0"]
    first = client.post("/api/v1/setup/starter-pack/install")
    second = client.post("/api/v1/setup/starter-pack/install")
    assert first.status_code == second.status_code == 202
    assert first.json()["kind"] == STARTER_PACK_KIND
    assert first.json()["id"] == second.json()["id"], "a double click answers the live job, not a second install"


def test_mcp_twins_drive_the_same_endpoints(tmp_path: Path) -> None:
    import asyncio
    from http.server import BaseHTTPRequestHandler

    from apps.opendj_cli.mcp_sdk import MCPServer
    from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error
    from apps.opendj_cli.mcp_starter_pack_tools import register_starter_pack_tools

    calls: list[tuple[str, str]] = []
    job = {"id": "j1", "kind": "setup.starter-pack", "status": "running", "progress": 0.5, "message": "half"}

    class Engine(BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def _send(self, body: dict[str, object], code: int = 200) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            calls.append(("GET", self.path))
            if self.path == "/api/v1/jobs/j1":
                self._send({**job, "status": "succeeded", "progress": 1.0})
            else:
                self._send({"state": "available"})

        def do_POST(self) -> None:
            calls.append(("POST", self.path))
            self._send(job, 202)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    lock = tmp_path / "engine.lock"
    lock.write_text(json.dumps({"host": "127.0.0.1", "port": httpd.server_address[1]}), encoding="utf-8")
    try:
        server = MCPServer("starter-pack-test")
        register_starter_pack_tools(
            server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
        )
        status = asyncio.run(server.call_tool("starter_pack_status", {}))
        assert status.structured_content == {"state": "available"}
        done = asyncio.run(server.call_tool("starter_pack_install", {}))
        assert done.structured_content["status"] == "succeeded"
        assert calls == [
            ("GET", "/api/v1/setup/starter-pack"),
            ("POST", "/api/v1/setup/starter-pack/install"),
            ("GET", "/api/v1/jobs/j1"),
        ]
    finally:
        httpd.shutdown()
        httpd.server_close()
