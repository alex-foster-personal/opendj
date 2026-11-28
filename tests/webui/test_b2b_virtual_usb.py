"""VUSB-01..07: virtual USB, lending playlists to the B2B peer.

Real HTTP throughout: the LENDER is a full ``create_app`` engine served by uvicorn on a
loopback port with a real state.db, a real MP3 and a real own-beatgrid record; the
BORROWER is a second ``create_app`` engine that reaches it through the peer URL, exactly
as two laptops would. The listener is the real ``ThreadingHTTPServer``.

[if] link.tempo_sync is off [then] every /b2b/usb route answers 403, [else stop].
[if] a playlist is not lent [then] its tracks' export audio and anlz answer 404 VUSB_NOT_SHARED, [else stop].
[if] a lent track loads on the borrower [then] its bytes equal the lender's file and its grid is the lender's, [else stop].
[if] the borrower caches a track [then] its own state.db gains no track row, [else stop].
[if] the lender goes away [then] a cached track still loads and an uncached one is 502 VUSB_PEER_UNREACHABLE, [else stop].
[if] a partial download resumes onto wrong bytes [then] the hash check refuses it and nothing is cached, [else stop].
[if] the borrower already owns the same file [then] audio is served from its library with no transfer, [else stop].
[if] the listener is asked for a non-allowlisted route [then] 404, [else stop].
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.analysis.lanes import LaneResult
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import upsert_record
from apps.b2b_pairing import b2b_door, peer_listener
from apps.b2b_session import peer_usb
from apps.b2b_session import peer_usb_cache as cache
from apps.b2b_session import peer_usb_cache_download as cache_download
from apps.shared import runtime_policy
from apps.shared.hashing import sha256_audio_payload, sha256_file
from apps.shared.state import db as state_db
from apps.shared.state import sync_stamp
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, StateBackend
from apps.webui.server.routes import b2b_peer
from apps.webui.server.routes.b2b_usb_peer import CACHED_ANLZ_POINTS
from apps.webui.server.routes.usb_tracks import UsbStickLibraryOut, UsbStickTrackOut
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = [pytest.mark.requirement(f"VUSB-0{n}") for n in range(1, 8)]

REPO_ROOT = Path(__file__).resolve().parents[2]
SONG_A = REPO_ROOT / "tests" / "fixtures" / "conformance" / "03-8-hot-cues" / "audio" / "cues.mp3"
SONG_B = REPO_ROOT / "tests" / "fixtures" / "app-acceptance" / "library" / "04-acceptance-kick-124.mp3"
SID_A = "a" * 40
SID_B = "b" * 40
SID_PRIVATE = "c" * 40
LENDER_LABEL = "lender-fixture-mac"
#: The lender's persisted id, seeded into its data dir by ``world`` (a fresh one is random).
LENDER_ID = "5e1ec7ab1e00"
TOKEN = "fixture-token-0123456789"


class _Flags:
    def __init__(self, on: bool) -> None:
        self.on = on

    def enabled(self, flag_id: str) -> bool:
        # create_app's startup also asks the booth and lighting flags; only Link is under test.
        return self.on if flag_id == "link.tempo_sync" else False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_state(state_path: Path, tracks: dict[str, Path]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    conn = state_db.open_rw(state_path)
    try:
        machine_id = sync_stamp.ensure_local_machine(conn)
        conn.execute(
            "INSERT INTO sync_policies(machine_id, asset_kind, mode, cache_budget_mb, updated_at) "
            "VALUES (?, 'audio', 'pinned', 100, '2026-01-01')",
            (machine_id,),
        )
        for sid, path in tracks.items():
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, file_path, content_hash, created_at, updated_at) "
                "VALUES (?, 'inferred', 210000, ?, ?, '2026-01-01', '2026-01-01')",
                (sid, str(path), _sha(path)),
            )
            conn.execute(
                "INSERT INTO track_locations(stable_id, machine_id, kind, role, file_path, available, content_hash, "
                "created_at, updated_at) VALUES (?, ?, 'local', 'primary', ?, 1, ?, '2026-01-01', '2026-01-01')",
                (sid, machine_id, str(path), _sha(path)),
            )
        conn.commit()
    finally:
        conn.close()


def _seed_lender_library(state_path: Path) -> None:
    """The lender's titles, artists, BPM/key and playlists, in its real state.db, so the
    export reads them through the production ``SqliteBackend`` (never an in-memory stand-in)."""
    meta = {
        SID_A: ("Lent Song", 210000, 120.0, "8A"),
        SID_B: ("Second Lent", 8000, 124.0, "5A"),
        SID_PRIVATE: ("Private", 210000, None, None),
    }
    conn = state_db.open_rw(state_path)
    try:
        for sid, (title, duration_ms, bpm, key) in meta.items():
            conn.execute(
                "UPDATE tracks SET title = ?, artists_json = '[\"Lender\"]', duration_ms = ? WHERE stable_id = ?",
                (title, duration_ms, sid),
            )
            for name, value in (("bpm", bpm), ("key", key)):
                if value is not None:
                    conn.execute(
                        "INSERT INTO track_fields(stable_id, field_name, value_json, source, modified_at) "
                        "VALUES (?, ?, ?, 'rekordbox', '2026-01-01')",
                        (sid, name, json.dumps(value)),
                    )
        for playlist_id, name, members in (
            ("pl-lent", "Peak Time", [SID_A, SID_B]),
            ("pl-private", "Not Lent", [SID_PRIVATE]),
        ):
            conn.execute(
                "INSERT INTO playlists(playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
                "VALUES (?, ?, 'rekordbox', ?, '2026-01-01', '2026-01-01')",
                (playlist_id, name, playlist_id),
            )
            conn.executemany(
                "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
                [(playlist_id, sid, i) for i, sid in enumerate(members)],
            )
        conn.commit()
    finally:
        conn.close()


def _seed_own_beatgrid(state_path: Path, stable_id: str) -> list[dict[str, Any]]:
    beats = [{"t": round(i * 0.5, 5), "n": (i % 4) + 1, "bpm": 120.0} for i in range(32)]
    payload = {
        "beats": beats,
        "beats_per_bar": 4,
        "beats_per_bar_status": "unmeasured",
        "bpm": 120.0,
        "bpm_confidence": 0.9,
        "octave_reason": "in_band",
        "first_downbeat_s": 0.0,
        "tempo_changes": [],
        "static_grid_untrusted": False,
    }
    upsert_record(
        AnalysisRecord(
            stable_id=stable_id,
            backend="own_beatgrid.backfill",
            backend_version="1.0.0",
            analyzed_at=datetime.now(UTC),
            duration_s=64.0,
            sample_rate=44100,
            bpm=120.0,
            bpm_confidence=0.9,
            key_camelot="",
            key_openkey="",
            key_confidence=0.0,
            energy=0,
            producer="backfill",
            producer_version="1.0.0",
            uses_model=False,
            model_sha256=None,
            decode_fingerprint="sha256:" + "2f" * 32,
            lanes={"beatgrid": LaneResult(status="ok", payload=payload)},
        ),
        db_path=state_path,
    )
    return beats


def _engine(backend: StateBackend, state_path: Path, *, flag_on: bool = True) -> FastAPI:
    app = create_app(
        backend=backend,
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        syncthing_status_fn=lambda: None,
        state_db_path=str(state_path),
    )
    app.state.feature_flags = _Flags(flag_on)
    app.state.analysis_db_path = state_path
    return app


def _track_count(state_path: Path) -> int:
    conn = sqlite3.connect(state_path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0])
    finally:
        conn.close()


@dataclass
class World:
    lender_url: str
    lender_state: Path
    lender_data: Path
    lender_server: uvicorn.Server
    borrower: TestClient
    borrower_state: Path
    borrower_data: Path
    beats: list[dict[str, Any]]

    def lent(self) -> httpx.Client:
        return httpx.Client(base_url=self.lender_url, timeout=30)

    def peer_track(self, sid: str) -> str:
        return peer_usb.peer_track_id(LENDER_ID, sid)


def _serve(app: FastAPI) -> tuple[str, uvicorn.Server]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert time.monotonic() < deadline, "uvicorn did not start"
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}", server


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    assert SONG_A.is_file() and SONG_B.is_file()
    monkeypatch.delenv(b2b_peer.PEER_URL_ENV, raising=False)
    monkeypatch.delenv(b2b_peer.PEER_TOKEN_ENV, raising=False)
    monkeypatch.setenv(b2b_peer.MACHINE_LABEL_ENV, LENDER_LABEL)
    lender_data, borrower_data = tmp_path / "lender", tmp_path / "borrower"
    lender_state = lender_data / "state" / "state.db"
    _seed_state(lender_state, {SID_A: SONG_A, SID_B: SONG_B, SID_PRIVATE: SONG_A})
    peer_usb.atomic_write_text(lender_data / peer_usb.LENDER_ID_RELPATH, LENDER_ID + "\n")
    beats = _seed_own_beatgrid(lender_state, SID_A)
    # resolve_playable_audio reads these module globals: they name the LENDER's library.
    monkeypatch.setattr(rb_config, "STATE_DB", lender_state)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent-master.db")
    monkeypatch.setattr(rb_config, "DATA_DIR", lender_data)
    _seed_lender_library(lender_state)
    # The production backend over the lender's real state.db: playlists, bulk track reads
    # and file paths all go through the code a lending laptop runs.
    lender_url, server = _serve(_engine(SqliteBackend(lender_state), lender_state))
    borrower_state = borrower_data / "state" / "state.db"
    _seed_state(borrower_state, {})
    with TestClient(
        _engine(SqliteBackend(borrower_state), borrower_state),
        raise_server_exceptions=False,
        base_url="http://127.0.0.1",
    ) as borrower:
        assert borrower.put("/api/v1/b2b/peer", json={"url": lender_url}).status_code == 200
        yield World(lender_url, lender_state, lender_data, server, borrower, borrower_state, borrower_data, beats)
    server.should_exit = True


def _lend(world: World) -> None:
    with world.lent() as lender:
        assert lender.put("/api/v1/b2b/usb/shares/pl-lent").status_code == 200


# ---------------------------------------------------------------- flag


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/v1/b2b/usb/shares"),
        ("PUT", "/api/v1/b2b/usb/shares/pl-1"),
        ("GET", "/api/v1/b2b/usb/export"),
        ("GET", f"/api/v1/b2b/usb/export/tracks/{SID_A}/audio"),
        ("GET", "/api/v1/b2b/usb/volumes"),
        ("GET", f"/api/v1/b2b/usb/tracks/usb-peer-{'0' * 12}-x/audio"),
        ("GET", "/api/v1/b2b/usb/cache"),
    ],
)
def test_every_vusb_route_is_403_with_the_flag_off(tmp_path: Path, method: str, path: str) -> None:
    state = tmp_path / "state" / "state.db"
    _seed_state(state, {})
    client = TestClient(_engine(InMemoryBackend(), state, flag_on=False))
    response = client.request(method, path)
    assert response.status_code == 403, response.text
    on = TestClient(_engine(InMemoryBackend(), state, flag_on=True))
    assert on.get("/api/v1/b2b/usb/shares").status_code == 200  # control: the same app answers with the flag on


# ---------------------------------------------------------------- lender


def test_share_lifecycle_lives_in_a_file_not_state_db(world: World) -> None:
    before = _track_count(world.lender_state)
    with world.lent() as lender:
        assert lender.get("/api/v1/b2b/usb/shares").json()["shares"] == []
        shared = lender.put("/api/v1/b2b/usb/shares/pl-lent").json()
        assert [(s["playlist_id"], s["name"], s["track_count"]) for s in shared["shares"]] == [
            ("pl-lent", "Peak Time", 2)
        ]
        assert shared["lender_id"] == LENDER_ID
        again = lender.put("/api/v1/b2b/usb/shares/pl-lent").json()
        assert again["shares"][0]["shared_at"] == shared["shares"][0]["shared_at"]
        missing = lender.put("/api/v1/b2b/usb/shares/no-such-playlist")
        assert missing.status_code == 404 and missing.json()["detail"]["code"] == "VUSB_PLAYLIST_NOT_FOUND"
        assert lender.delete("/api/v1/b2b/usb/shares/pl-private").json()["detail"]["code"] == "VUSB_NOT_SHARED"
        assert lender.delete("/api/v1/b2b/usb/shares/pl-lent").json()["shares"] == []
    assert peer_usb.shares_path(world.lender_data).is_file()
    assert _track_count(world.lender_state) == before


def test_export_lists_only_lent_playlists_and_refuses_the_rest(world: World) -> None:
    with world.lent() as lender:
        assert lender.get("/api/v1/b2b/usb/export").json()["tracks"] == []
        refused = lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_A}/audio")
        assert refused.status_code == 404 and refused.json()["detail"]["code"] == "VUSB_NOT_SHARED"
        _lend(world)
        export = lender.get("/api/v1/b2b/usb/export").json()
        assert [p["name"] for p in export["playlists"]] == ["Peak Time"]
        assert [t["stable_id"] for t in export["tracks"]] == [SID_A, SID_B]
        assert export["tracks"][0]["content_hash"] == _sha(SONG_A)
        summary = lender.get("/api/v1/b2b/usb/export?summary=1").json()
        assert summary == {
            "lender_id": LENDER_ID,
            "name": LENDER_LABEL,
            "counts": {"playlists": 1, "tracks": 2},
            "revision": export["revision"],
        }
        assert isinstance(summary["revision"], str) and summary["revision"]
        ok = lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_A}/audio", headers={"Range": "bytes=0-9"})
        assert ok.status_code == 206 and ok.content == SONG_A.read_bytes()[:10]
        private = lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_PRIVATE}/audio")
        assert private.status_code == 404 and private.json()["detail"]["code"] == "VUSB_NOT_SHARED"
        assert lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_PRIVATE}/anlz").status_code == 404
        lent_anlz = lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_A}/anlz?points=200").json()
        library_anlz = lender.get(f"/api/v1/tracks/{SID_A}/anlz?points=200").json()
        assert lent_anlz == library_anlz
        assert lent_anlz["beatgrid"]["beat_count"] == 32


# ---------------------------------------------------------------- borrower


def test_borrower_sees_the_virtual_stick_and_loads_a_track_from_its_cache(world: World) -> None:
    _lend(world)
    b = world.borrower
    volumes = b.get("/api/v1/b2b/usb/volumes").json()
    assert volumes["reason"] is None
    assert volumes["volumes"] == [
        {
            "id": f"peer:{LENDER_ID}",
            "name": LENDER_LABEL,
            "lender_id": LENDER_ID,
            "present": True,
            "playlists": 1,
            "tracks": 2,
            "revision": volumes["volumes"][0]["revision"],
        }
    ]
    library = b.get(f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library").json()
    assert library["volume_uuid"] == f"peer-{LENDER_ID}" and library["peer_reachable"] is True
    assert [(p["id"], p["name"], p["track_ids"]) for p in library["playlists"]] == [
        ("pl-1", "Peak Time", [world.peer_track(SID_A), world.peer_track(SID_B)]),
    ]
    assert library["in_your_library"] == 0
    # The peer stick goes through the same strict wire parser as a physical stick: every row
    # validates as the physical stick's own track model, so a field that model gains is not missed.
    for row in library["tracks"]:
        assert set(UsbStickTrackOut.model_fields) <= set(row), set(UsbStickTrackOut.model_fields) - set(row)
        UsbStickTrackOut.model_validate({k: v for k, v in row.items() if k in UsbStickTrackOut.model_fields})
    assert {row["analysis_state"] for row in library["tracks"]} == {"stick"}
    # Same for the library envelope; the stick's local-analysis job fields are the one
    # deliberate exception (a peer stick carries the lender's analysis, nothing runs here), and
    # so are the physical export-file flags (a peer stick has no PIONEER/ folder to probe).
    stick_only = {"analysis_counts", "analysis_job", "has_pdb", "has_onelibrary", "browse_source"}
    assert set(UsbStickLibraryOut.model_fields) - stick_only <= set(library), set(
        UsbStickLibraryOut.model_fields
    ) - set(library)
    assert (library["source"], library["truncated"]) == ("export_pdb", None)
    track_id = world.peer_track(SID_A)
    track = b.get(f"/api/v1/b2b/usb/tracks/{track_id}").json()
    assert (track["stable_id"], track["title"], track["bpm"], track["key"]) == (track_id, "Lent Song", 120.0, "8A")
    audio = b.get(f"/api/v1/b2b/usb/tracks/{track_id}/audio")
    assert audio.status_code == 200 and audio.content == SONG_A.read_bytes()
    assert audio.headers["x-audio-source"] == "peer-usb-cache" and audio.headers["x-peer-verified"] == "1"
    ranged = b.get(f"/api/v1/b2b/usb/tracks/{track_id}/audio", headers={"Range": "bytes=100-109"})
    assert ranged.status_code == 206 and ranged.content == SONG_A.read_bytes()[100:110]
    anlz = b.get(f"/api/v1/b2b/usb/tracks/{track_id}/anlz?points=200").json()
    assert anlz["stable_id"] == track_id
    assert anlz["beatgrid"]["beats"] == world.beats
    assert len(b.get(f"/api/v1/b2b/usb/tracks/{track_id}/hot-cues").json()) == 8
    assert b.get(f"/api/v1/b2b/usb/tracks/{track_id}/artwork").json()["detail"]["code"] == "VUSB_NO_ARTWORK"
    status = b.get("/api/v1/b2b/usb/cache").json()
    on_disk = sum(p.stat().st_size for p in Path(status["root"]).rglob("*") if p.is_file())
    assert status["entries"] == 1 and status["bytes"] == on_disk > SONG_A.stat().st_size, "audio plus its sidecars"
    assert Path(status["root"]).is_relative_to(world.borrower_data)
    assert _track_count(world.borrower_state) == 0


def _status_door(status: int) -> ThreadingHTTPServer:
    """A LAN door that answers every GET with ``status`` (a lender whose engine errors)."""

    class Door(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'{"detail":"fixture door"}'
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Door)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# - [if] a reachable lender's error (500) falls back to the saved export [then] a broken
#   peer looks like an offline-but-valid library and the real failure is hidden
# - [if] a door whose engine is gone (502) does not fall back [then] cached tracks vanish
#   from the tree the moment the lender's engine restarts
def test_only_an_unavailable_peer_falls_back_to_the_saved_export(world: World) -> None:
    _lend(world)
    library_path = f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library"
    assert world.borrower.get(library_path).json()["peer_reachable"] is True  # saves the export
    for status, fallback in ((500, False), (422, False), (502, True), (503, True)):
        door = _status_door(status)
        try:
            world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{door.server_address[1]}"})
            answer = world.borrower.get(library_path)
            if fallback:
                assert answer.status_code == 200 and answer.json()["peer_reachable"] is False, (status, answer.text)
            else:
                assert answer.status_code == 502 and answer.json()["detail"]["code"] == "VUSB_PEER_ERROR", (
                    status,
                    answer.text,
                )
        finally:
            door.shutdown()
            door.server_close()


def test_cached_tracks_survive_the_peer_going_away(world: World) -> None:
    _lend(world)
    b = world.borrower
    cached, uncached = world.peer_track(SID_A), world.peer_track(SID_B)
    fetched = b.post(f"/api/v1/b2b/usb/tracks/{cached}/fetch").json()
    assert fetched == {"track_id": cached, "source": "peer-usb-cache", "bytes": SONG_A.stat().st_size, "verified": True}
    world.lender_server.should_exit = True
    deadline = time.monotonic() + 10
    while world.lender_server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"{world.lender_url}/api/v1/b2b/usb/export", timeout=1)
    assert b.get(f"/api/v1/b2b/usb/tracks/{cached}").status_code == 200
    assert b.get(f"/api/v1/b2b/usb/tracks/{cached}/audio").content == SONG_A.read_bytes()
    assert b.get(f"/api/v1/b2b/usb/tracks/{cached}/anlz").status_code == 200
    # A fetched track keeps the lender's cues offline too (hot cues read their own anlz variant).
    cues = b.get(f"/api/v1/b2b/usb/tracks/{cached}/hot-cues")
    assert cues.status_code == 200 and len(cues.json()) == 8, cues.text
    gone = b.get(f"/api/v1/b2b/usb/tracks/{uncached}/audio")
    assert gone.status_code == 502, gone.text
    assert gone.json()["detail"]["code"] in ("peer_unreachable", "VUSB_PEER_UNREACHABLE")
    offline = b.get(f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library").json()
    assert offline["peer_reachable"] is False
    assert {t["id"]: t["file_present"] for t in offline["tracks"]} == {cached: True, uncached: False}
    assert b.get("/api/v1/b2b/usb/volumes").json()["reason"] == "peer_unreachable"


def test_resume_appends_and_a_wrong_prefix_is_refused_by_the_hash(world: World) -> None:
    _lend(world)
    b = world.borrower
    root = cache.cache_root(world.borrower_data)
    body = SONG_A.read_bytes()
    entry = cache.entry_dir(root, LENDER_ID, SID_A)
    entry.mkdir(parents=True)
    (entry / "audio.part").write_bytes(b"X" * 1000)  # wrong bytes: only a real resume keeps them
    refused = b.post(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/fetch")
    assert refused.status_code == 502 and refused.json()["detail"]["code"] == "VUSB_HASH_MISMATCH"
    assert not (entry / "audio").exists() and not (entry / "audio.part").exists()
    # The refusal also drops the cached row, so a retagged lender file is re-read, not refused forever.
    assert not (entry / "track.json").exists()
    (entry / "audio.part").write_bytes(body[:1000])  # control: the right prefix resumes to the right file
    resumed = b.post(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/fetch")
    assert resumed.status_code == 200 and resumed.json()["verified"] is True
    assert (entry / "audio").read_bytes() == body


def test_a_track_the_borrower_owns_is_served_from_its_library(world: World, tmp_path: Path) -> None:
    _lend(world)
    # The borrower's own library holds SONG_A (same hash); its audio resolves through the
    # same believed-state path as any library track.
    world.borrower.app.state.analysis_db_path = world.lender_state
    track_id = world.peer_track(SID_A)
    library = world.borrower.get(f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library").json()
    assert library["in_your_library"] == 2
    audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/audio")
    assert audio.status_code == 200 and audio.headers["x-audio-source"] == "library-dedup"
    assert audio.headers["x-content-type-options"] == "nosniff"
    assert audio.headers["content-type"].startswith("audio/")
    assert audio.content == SONG_A.read_bytes()
    assert world.borrower.get("/api/v1/b2b/usb/cache").json()["entries"] == 0


def test_an_owned_copy_that_is_not_playable_here_falls_back_to_the_peer(world: World, tmp_path: Path) -> None:
    _lend(world)
    # The borrower's library names SONG_A's hash, but that row has no playable file here.
    owned_state = tmp_path / "owned" / "state" / "state.db"
    gone = tmp_path / "gone.mp3"
    gone.write_bytes(b"placeholder")
    _seed_state(owned_state, {"f" * 40: gone})
    gone.unlink()
    conn = sqlite3.connect(owned_state)
    conn.execute("UPDATE tracks SET content_hash = ? WHERE stable_id = ?", (_sha(SONG_A), "f" * 40))
    conn.commit()
    conn.close()
    world.borrower.app.state.analysis_db_path = owned_state
    audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/audio")
    assert audio.status_code == 200 and audio.headers["x-audio-source"] == "peer-usb-cache"
    assert audio.content == SONG_A.read_bytes()


def test_a_different_lender_on_the_same_url_is_refused_not_mixed(world: World) -> None:
    _lend(world)
    other = world.borrower.get(f"/api/v1/b2b/usb/volumes/peer:{'0' * 12}/library")
    assert other.status_code == 409 and other.json()["detail"]["code"] == "VUSB_PEER_CHANGED"
    bad = world.borrower.get("/api/v1/b2b/usb/tracks/usb-peer-zz-../audio")
    assert bad.status_code in (404, 422)


def test_no_peer_configured_is_named(tmp_path: Path) -> None:
    state = tmp_path / "state" / "state.db"
    _seed_state(state, {})
    client = TestClient(_engine(InMemoryBackend(), state))
    assert client.get("/api/v1/b2b/usb/volumes").json()["reason"] == "no_peer_url"
    missing = client.get(f"/api/v1/b2b/usb/tracks/usb-peer-{LENDER_ID}-{SID_A}")
    assert missing.status_code == 409 and missing.json()["detail"]["code"] == "no_peer_url"


# ---------------------------------------------------------------- listener


def test_listener_forwards_only_the_export_allowlist(world: World) -> None:
    _lend(world)
    port = _free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), peer_listener.make_handler(world.lender_url, TOKEN))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url, auth = f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {TOKEN}"}
    try:
        assert httpx.get(f"{url}/api/v1/b2b/usb/export", headers=auth).json()["lender_id"] == LENDER_ID
        assert httpx.get(f"{url}/api/v1/b2b/usb/export").status_code == 401
        assert httpx.get(f"{url}/api/v1/b2b/usb/shares", headers=auth).status_code == 404
        assert httpx.get(f"{url}/api/v1/tracks/{SID_PRIVATE}/audio", headers=auth).status_code == 404
        assert httpx.put(f"{url}/api/v1/b2b/usb/shares/pl-private", headers=auth).status_code == 405
        assert httpx.get(f"{url}/api/v1/b2b/usb/export?summary=1&x=1", headers=auth).status_code == 422
        ranged = httpx.get(
            f"{url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio", headers={**auth, "Range": "bytes=10-19"}
        )
        assert ranged.status_code == 206 and ranged.content == SONG_A.read_bytes()[10:20]
        head = httpx.head(f"{url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio", headers=auth)
        assert head.status_code == 200 and int(head.headers["content-length"]) == SONG_A.stat().st_size
        private = httpx.get(f"{url}/api/v1/b2b/usb/export/tracks/{SID_PRIVATE}/audio", headers=auth)
        assert private.status_code == 404
        # The borrower path end to end through the listener with the token.
        world.borrower.put("/api/v1/b2b/peer", json={"url": url, "token": TOKEN})
        audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_B)}/audio")
        assert audio.status_code == 200 and audio.content == SONG_B.read_bytes()
    finally:
        server.shutdown()
        server.server_close()


@dataclass
class _PairedHost:
    """The door's host protocol with a settable pairing token; nearby is off."""

    token: str | None
    device_id: str = "fixture-device"
    label: str = "Fixture"
    nearby: Any = None
    relay: Any = None

    def paired_token(self) -> str | None:
        return self.token

    def invite_open(self) -> bool:
        return False

    def pair_start(self, body: dict[str, Any], source_ip: str) -> dict[str, Any]:
        raise AssertionError("no pairing in this test")

    def pair_finish(self, body: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("no pairing in this test")


# - [if] the paired LAN door does not forward the virtual USB routes [then] a paired borrower
#   (whose peer URL is the door) sees no lent stick at all
# - [if] the door serves them before pairing, or after Forget [then] an unpaired laptop reads lent audio
def test_paired_door_serves_the_virtual_usb_allowlist(world: World) -> None:
    _lend(world)
    host = _PairedHost(token=TOKEN)
    door = b2b_door.Door(host, lambda: world.lender_url, 0, bind="127.0.0.1")
    url, auth = f"http://127.0.0.1:{door.port}", {"Authorization": f"Bearer {TOKEN}"}
    try:
        assert httpx.get(f"{url}/api/v1/b2b/usb/export", headers=auth).json()["lender_id"] == LENDER_ID
        assert httpx.get(f"{url}/api/v1/b2b/now-playing", headers=auth).status_code != 404, (
            "control: the LINK-25 read still forwards"
        )
        assert httpx.get(f"{url}/api/v1/b2b/usb/export").status_code == 401
        assert httpx.get(f"{url}/api/v1/b2b/usb/shares", headers=auth).status_code == 404
        assert httpx.get(f"{url}/api/v1/b2b/usb/export?summary=1&x=1", headers=auth).status_code == 422
        ranged = httpx.get(
            f"{url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio", headers={**auth, "Range": "bytes=10-19"}
        )
        assert ranged.status_code == 206 and ranged.content == SONG_A.read_bytes()[10:20]
        head = httpx.head(f"{url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio", headers=auth)
        assert head.status_code == 200 and int(head.headers["content-length"]) == SONG_A.stat().st_size
        assert httpx.get(f"{url}/api/v1/b2b/usb/export/tracks/{SID_PRIVATE}/audio", headers=auth).status_code == 404
        world.borrower.put("/api/v1/b2b/peer", json={"url": url, "token": TOKEN})
        audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_B)}/audio")
        assert audio.status_code == 200 and audio.content == SONG_B.read_bytes()
        host.token = None  # Forget: the very next read is refused, even with the old token.
        assert httpx.get(f"{url}/api/v1/b2b/usb/export", headers=auth).status_code == 401
    finally:
        door.stop()


# ---------------------------------------------------------------- pure halves


# - [if] the lender id follows the machine label [then] two laptops with one label share a
#   borrower's cache namespace, and a DJ-name rename orphans every borrower's cache
# - [if] a malformed id file is silently regenerated [then] borrowers see a new lender
def test_lender_id_is_random_persisted_and_label_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one, two = tmp_path / "one", tmp_path / "two"
    first = peer_usb.lender_id(one)
    assert first == peer_usb.lender_id(one), "stable across calls (and restarts: it is a file)"
    assert (one / peer_usb.LENDER_ID_RELPATH).read_text(encoding="utf-8").strip() == first
    monkeypatch.setenv(b2b_peer.MACHINE_LABEL_ENV, "same-label")
    assert peer_usb.lender_id(two) != first, "two data dirs with one label get distinct ids"
    (two / peer_usb.LENDER_ID_RELPATH).write_text("not-hex\n", encoding="utf-8")
    with pytest.raises(peer_usb.PeerUsbError) as refused:
        peer_usb.lender_id(two)
    assert refused.value.code == "VUSB_LENDER_ID_MALFORMED"


# - [if] concurrent lends race on the shares file [then] one is lost or a temp file is moved twice
def test_concurrent_lends_are_all_kept(tmp_path: Path) -> None:
    ids = [f"pl-{n}" for n in range(24)]
    barrier = threading.Barrier(len(ids))

    def lend(playlist_id: str) -> None:
        barrier.wait()
        peer_usb.add_share(tmp_path, playlist_id)

    threads = [threading.Thread(target=lend, args=(pid,)) for pid in ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(s.playlist_id for s in peer_usb.read_shares(tmp_path)) == sorted(ids)
    assert [p.name for p in peer_usb.shares_path(tmp_path).parent.iterdir() if p.name.endswith(".tmp")] == []


def test_eviction_drops_least_recently_served_and_never_the_new_file(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    paths = []
    for i, sid in enumerate(("old", "mid", "new")):
        entry = cache.entry_dir(root, LENDER_ID, sid)
        entry.mkdir(parents=True)
        (entry / "audio").write_bytes(b"x" * 100)
        os.utime(entry / "audio", (1000 + i, 1000 + i))
        paths.append(entry / "audio")
    assert cache.evict(root, 250, keep=paths[2].parent) == [paths[0].parent]
    assert cache.evict(root, 50, keep=paths[2].parent) == [paths[1].parent]
    assert paths[2].exists()
    assert cache.evict(root, 1000) == []


# - [if] only audio bytes count toward the cap [then] analysis payloads requested at many
#   resolutions, track rows and saved exports fill the disk while /cache reports room
def test_the_cap_counts_every_cached_byte_and_evicts_entries_whole(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    old = cache.entry_dir(root, LENDER_ID, "old")
    old.mkdir(parents=True)
    (old / "anlz-1200.json").write_bytes(b"a" * 600)
    (old / "track.json").write_bytes(b"t" * 100)
    os.utime(old / "anlz-1200.json", (1000, 1000))
    os.utime(old / "track.json", (1000, 1000))
    new = cache.entry_dir(root, LENDER_ID, "new")
    new.mkdir(parents=True)
    (new / "audio").write_bytes(b"x" * 300)
    (root / LENDER_ID / "export.json").write_bytes(b"e" * 50)
    assert cache.status(root)["bytes"] == 1050, "analysis, track rows and the export all count"
    assert cache.evict(root, 1000, keep=new) == [old], "an audio-less entry is still evictable, as a unit"
    assert not old.exists() and cache.status(root)["bytes"] == 350


# - [if] a failed transfer's kept .part is not counted until some later download succeeds
#   [then] repeated failures across tracks grow the cache past its cap
def _audio_door(content_type: str, body: bytes, drip_s: float = 0.0) -> ThreadingHTTPServer:
    """A lender door answering every GET 200 with ``body`` as ``content_type``, one byte
    per ``drip_s`` when set (a peer dripping under the read timeout)."""

    class Door(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            for i in range(len(body)) if drip_s else ():
                self.wfile.write(body[i : i + 1])
                self.wfile.flush()
                time.sleep(drip_s)
            if not drip_s:
                self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Door)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# - [if] a non-audio answer is cached and served as opaque bytes [then] the "audio only"
#   guard the spec promises is not real
def test_a_non_audio_lender_answer_is_refused_before_it_is_written(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    door = _audio_door("text/html; charset=utf-8", b"<script>alert(1)</script>")
    try:
        url = f"http://127.0.0.1:{door.server_address[1]}/audio"
        with pytest.raises(peer_usb.PeerUsbError) as refused:
            cache.ensure_audio(root, LENDER_ID, "html", peer=lambda: (url, {}), hashes=[], size_bytes=None)
        assert refused.value.code == "VUSB_NOT_AUDIO"
        assert cache.status(root)["bytes"] == 0, "nothing of a non-audio answer is kept"
    finally:
        door.shutdown()
        door.server_close()


# - [if] the whole-transfer deadline is only checked per buffered MiB [then] a peer dripping
#   bytes under the read timeout pins a worker far past the deadline
def test_the_download_deadline_holds_against_a_dripping_peer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cache_download, "DOWNLOAD_DEADLINE_S", 0.5)
    door = _audio_door("audio/mpeg", b"x" * 100, drip_s=0.1)
    try:
        url = f"http://127.0.0.1:{door.server_address[1]}/audio"
        started = time.monotonic()
        with pytest.raises(peer_usb.PeerUsbError) as late:
            cache.ensure_audio(
                tmp_path / "cache", LENDER_ID, "drip", peer=lambda: (url, {}), hashes=[], size_bytes=None
            )
        assert late.value.code == "VUSB_PEER_UNREACHABLE" and "outlived" in late.value.message, late.value.message
        assert time.monotonic() - started < 3.0, "the deadline fired near 0.5 s, not after the whole 10 s drip"
    finally:
        door.shutdown()
        door.server_close()


# - [if] a cached row is trusted without the live-row contract [then] a row missing its
#   hashes silently turns off verification and dedup for every later download
def test_an_invalid_cached_row_is_dropped_and_re_read(world: World) -> None:
    _lend(world)
    entry = cache.entry_dir(cache.cache_root(world.borrower_data), LENDER_ID, SID_A)
    entry.mkdir(parents=True)
    (entry / "track.json").write_text('{"stable_id": "' + SID_A + '", "title": "stale"}', encoding="utf-8")
    track = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}")
    assert track.status_code == 200 and track.json()["title"] == "Lent Song", track.text
    reread = cache.read_json(entry / "track.json")
    assert reread is not None and "content_hash" in reread, "the re-read row is complete"


# - [if] the payload hash reads the format from the download's own name (audio.part)
#   [then] a lender row carrying only its tag-free audio_hash never verifies
def test_a_payload_only_lender_hash_verifies_a_retagged_download(tmp_path: Path) -> None:
    audio = b"\xff\xfb\x90\x00" + bytes(range(256)) * 64
    tag_body = b"TIT2" + (9).to_bytes(4, "big") + b"\0\0" + b"\0Retagged"
    tagged = b"ID3\x04\x00\x00" + bytes([0, 0, 0, len(tag_body)]) + tag_body + audio
    reference = tmp_path / "ref.mp3"
    reference.write_bytes(tagged)
    payload_only = sha256_audio_payload(reference)
    assert payload_only != sha256_file(reference), "control: the tag changes the whole-file hash"
    door = _audio_door("audio/mpeg", tagged)
    try:
        url = f"http://127.0.0.1:{door.server_address[1]}/audio"
        got = cache.ensure_audio(
            tmp_path / "cache", LENDER_ID, "tagged", peer=lambda: (url, {}), hashes=[payload_only], size_bytes=None
        )
        assert got.verified is True and got.path.read_bytes() == tagged
    finally:
        door.shutdown()
        door.server_close()


# - [if] saved exports are never eviction candidates [then] a borrower meeting many lenders
#   keeps 32 MB per lender forever, past the cap
def test_an_orphan_lender_export_is_evicted_but_a_live_one_is_kept(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    for lender, age in (("aaaaaaaaaaaa", 1000), ("bbbbbbbbbbbb", 2000)):
        (root / lender).mkdir(parents=True)
        (root / lender / "export.json").write_bytes(b"e" * 400)
        os.utime(root / lender / "export.json", (age, age))
    live = cache.entry_dir(root, "bbbbbbbbbbbb", "kept")
    live.mkdir()
    (live / "audio").write_bytes(b"x" * 100)
    evicted = cache.evict(root, 600, keep=live)  # as after writing that entry
    assert evicted == [(root / "aaaaaaaaaaaa").resolve()], "only the lender with no cached track goes"
    assert (root / "bbbbbbbbbbbb" / "export.json").exists() and (live / "audio").exists()


# - [if] a summary export missing its counts or name shows as a plausible stick [then]
#   lender contract drift is masked instead of named
def test_a_malformed_summary_export_is_named_not_shown_as_a_stick(world: World) -> None:
    door = _audio_door("application/json", b'{"lender_id": "' + LENDER_ID.encode() + b'", "name": "x"}')
    try:
        world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{door.server_address[1]}"})
        volumes = world.borrower.get("/api/v1/b2b/usb/volumes").json()
        assert volumes["volumes"] == [] and volumes["reason"] == "VUSB_EXPORT_MALFORMED", volumes
    finally:
        door.shutdown()
        door.server_close()
    with pytest.raises(peer_usb.PeerUsbError) as no_tracks:
        peer_usb.export_track({"lender_id": LENDER_ID}, SID_A)
    assert no_tracks.value.code == "VUSB_EXPORT_MALFORMED", "a missing tracks list is drift, not an unshare"


def test_a_failed_download_still_enforces_the_cap(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    old = cache.entry_dir(root, LENDER_ID, "old")
    old.mkdir(parents=True)
    (old / "audio").write_bytes(b"x" * 1000)
    cache.write_json(
        old / "audio.meta.json", {"media_type": "audio/mpeg", "size": 1000, "sha256": "0", "verified": False}
    )
    resumed = cache.entry_dir(root, LENDER_ID, "new")
    resumed.mkdir(parents=True)
    (resumed / "audio.part").write_bytes(b"y" * 800)
    gone = f"http://127.0.0.1:{_free_port()}/api/v1/b2b/usb/export/tracks/new/audio"
    with pytest.raises(peer_usb.PeerUsbError) as failed:
        # A hash to verify against is what makes a partial resumable (a hashless one restarts).
        cache.ensure_audio(
            root,
            LENDER_ID,
            "new",
            peer=lambda: (gone, {}),
            hashes=["sha256:" + "0" * 64],
            size_bytes=None,
            max_bytes=1500,
        )
    assert failed.value.code == "VUSB_PEER_UNREACHABLE"
    assert not old.exists(), "the older entry makes room for the kept partial"
    assert (resumed / "audio.part").stat().st_size == 800, "the partial itself is kept for resume"


@pytest.mark.parametrize(
    "bad",
    ["usb-peer-abc-x", f"usb-peer-{LENDER_ID}-..", f"usb-peer-{LENDER_ID}-a/b", "usb-ABCD-1", f"usb-peer-{LENDER_ID}-"],
)
def test_peer_track_ids_are_parsed_strictly(bad: str) -> None:
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.parse_peer_track_id(bad)
    assert raised.value.code == "VUSB_TRACK_ID_INVALID"
    assert peer_usb.parse_peer_track_id(f"usb-peer-{LENDER_ID}-{SID_A}") == (LENDER_ID, SID_A)


def _row(stable_id: str, **fields: Any) -> dict[str, Any]:
    """A complete lender export row (every wire key present), overridden by ``fields``."""
    row: dict[str, Any] = dict.fromkeys(peer_usb._ROW_FIELDS)
    return {**row, "stable_id": stable_id, **fields}


def test_an_export_naming_a_track_it_does_not_carry_is_refused() -> None:
    export: dict[str, Any] = {
        "lender_id": LENDER_ID,
        "name": "x",
        "tracks": [_row(SID_A)],
        "playlists": [{"name": "p", "track_ids": [SID_A, SID_B]}],
    }
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.stick_library_from_export(export, in_library=set(), read_ms=0.0)
    assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    export["playlists"][0]["track_ids"] = [SID_A]
    assert peer_usb.stick_library_from_export(export, in_library=set(), read_ms=0.0)["counts"]["playlist_entries"] == 1


def test_a_file_over_its_announced_size_is_refused_and_not_kept(world: World, tmp_path: Path) -> None:
    _lend(world)
    root = tmp_path / "cap-cache"
    url = f"{world.lender_url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio"
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        cache.ensure_audio(root, LENDER_ID, SID_A, peer=lambda: (url, {}), hashes=[], size_bytes=100)
    assert raised.value.code == "VUSB_FILE_TOO_LARGE"
    assert cache.status(root)["bytes"] == 0
    ok = cache.ensure_audio(root, LENDER_ID, SID_A, peer=lambda: (url, {}), hashes=[], size_bytes=SONG_A.stat().st_size)
    assert ok.size == SONG_A.stat().st_size and ok.media_type.startswith("audio/")  # control: the honest size passes


def test_head_never_starts_a_transfer(world: World) -> None:
    _lend(world)
    track_id = world.peer_track(SID_A)
    miss = world.borrower.head(f"/api/v1/b2b/usb/tracks/{track_id}/audio")
    assert miss.status_code == 404
    assert world.borrower.get("/api/v1/b2b/usb/cache").json()["entries"] == 0
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/audio").status_code == 200
    hit = world.borrower.head(f"/api/v1/b2b/usb/tracks/{track_id}/audio")
    assert hit.status_code == 200 and hit.headers["x-content-type-options"] == "nosniff"


def test_only_audio_media_types_are_served_from_the_engine_origin() -> None:
    assert cache.served_media_type("audio/mpeg; charset=x") == "audio/mpeg"
    assert cache.served_media_type("text/html") == "application/octet-stream"
    assert cache.served_media_type("") == "application/octet-stream"


def test_a_malformed_lender_row_is_refused_before_it_is_cached() -> None:
    export = {"tracks": [_row(SID_A, title=5)]}
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.export_track(export, SID_A)
    assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    assert peer_usb.export_track({"tracks": [_row(SID_A, title="ok")]}, SID_A)["title"] == "ok"
    # An absent key is not a null: a drifted lender omitting its hashes would otherwise turn
    # off verification and dedup without a word.
    drifted = _row(SID_A, title="ok")
    del drifted["content_hash"]
    with pytest.raises(peer_usb.PeerUsbError) as missing:
        peer_usb.export_track({"tracks": [drifted]}, SID_A)
    assert missing.value.code == "VUSB_EXPORT_MALFORMED" and "content_hash is missing" in missing.value.message


# - [if] a kept .part is at or past the lender's current file [then] the resume is
#   refused with 416 on every try, and that track can never load until the cache is cleared
@pytest.mark.parametrize("extra", [b"", b"stale-tail"], ids=["crash-after-last-byte", "file-shrank-since"])
def test_a_part_the_lender_cannot_resume_restarts_from_zero(world: World, extra: bytes) -> None:
    _lend(world)
    body = SONG_A.read_bytes()
    entry = cache.entry_dir(cache.cache_root(world.borrower_data), LENDER_ID, SID_A)
    entry.mkdir(parents=True)
    (entry / "audio.part").write_bytes(body + extra)
    with world.lent() as lender:  # control: the lender itself refuses this resume
        assert (
            lender.get(
                f"/api/v1/b2b/usb/export/tracks/{SID_A}/audio", headers={"Range": f"bytes={len(body) + len(extra)}-"}
            ).status_code
            == 416
        )
    fetched = world.borrower.post(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/fetch")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["verified"] is True
    assert (entry / "audio").read_bytes() == body and not (entry / "audio.part").exists()


# - [if] a lent track's library refusal crosses the B2B link verbatim [then] the peer reads
#   this laptop's absolute file paths (its home directory)
def test_a_lender_refusal_names_no_local_path_to_the_peer(world: World, tmp_path: Path) -> None:
    _lend(world)
    home = tmp_path / "lender-home-dir"
    home.mkdir()
    blocked = home / "blocked.mp3"
    os.mkfifo(blocked)  # opening a FIFO blocks: the audio route's probe refuses it by name
    conn = sqlite3.connect(world.lender_state)
    try:
        conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = ?", (str(blocked), SID_B))
        conn.execute("UPDATE track_locations SET file_path = ? WHERE stable_id = ?", (str(blocked), SID_B))
        conn.commit()
    finally:
        conn.close()
    world.lender_server.config.app.state.audio_access_timeout_s = 0.5
    with world.lent() as lender:
        local = lender.get(f"/api/v1/tracks/{SID_B}/audio")
        peer = lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_B}/audio")
    # Control: the library's own route does name the path, so the check below can fail.
    assert local.status_code == 503 and str(home) in local.text, local.text
    assert peer.status_code == 503 and peer.json()["detail"]["code"] == "AUDIO_ACCESS_BLOCKED"
    assert str(home) not in peer.text and "lender-home-dir" not in peer.text, peer.text


# ---------------------------------------------------------------- review round (PR #6357, Sol + Codex at 919beb9a3)


# - [if] a JSON write may leave its entry over the cap [then] repeated anlz variants grow
#   one entry past VUSB_CACHE_MAX_BYTES with no eviction victim
def test_a_capped_write_that_cannot_fit_is_removed_and_refused(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, "big")
    entry.mkdir(parents=True)
    (entry / "audio").write_bytes(b"x" * 900)
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        cache.write_json_capped(root, entry / "anlz-999.json", {"pad": "y" * 400}, max_bytes=1000)
    assert raised.value.code == "VUSB_CACHE_FULL"
    assert not (entry / "anlz-999.json").exists(), "the over-cap write is removed again"
    assert cache.status(root, 1000)["bytes"] <= 1000
    cache.write_json_capped(root, entry / "anlz-1.json", {"p": 1}, max_bytes=1000)  # control: a fitting write is kept
    assert (entry / "anlz-1.json").exists()


# - [if] downloads are admitted one by one against the cap [then] concurrent transfers
#   together outgrow it (three 2 GiB files in a 4 GiB cache)
def test_concurrent_downloads_reserve_the_cap_before_they_start(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    first, second = cache.entry_dir(root, LENDER_ID, "one"), cache.entry_dir(root, LENDER_ID, "two")
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    with cache._admitted(root, first, 6000, 10_000):
        with pytest.raises(peer_usb.PeerUsbError) as raised, cache._admitted(root, second, 6000, 10_000):
            pass
        assert raised.value.code == "VUSB_CACHE_FULL"
        with cache._admitted(root, second, 2000, 10_000):  # control: what fits is admitted
            pass
    with cache._admitted(root, second, 6000, 10_000):  # released: room again
        pass


# - [if] every anlz points variant is cached [then] a caller walking the points range
#   grows one entry without bound
def test_only_the_engines_own_anlz_variants_are_cached(world: World) -> None:
    _lend(world)
    track_id = world.peer_track(SID_A)
    entry = cache.entry_dir(cache.cache_root(world.borrower_data), LENDER_ID, SID_A)
    odd = next(
        p
        for p in range(runtime_policy.ANLZ_POINTS_MIN, runtime_policy.ANLZ_POINTS_MAX + 1)
        if p not in CACHED_ANLZ_POINTS
    )
    live = world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/anlz?points={odd}")
    assert live.status_code == 200, live.text
    assert not (entry / f"anlz-{odd}.json").exists(), "an off-path variant is served live, not kept"
    kept = world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/anlz?points={runtime_policy.ANLZ_POINTS_DEFAULT}")
    assert kept.status_code == 200 and (entry / f"anlz-{runtime_policy.ANLZ_POINTS_DEFAULT}.json").exists()  # control


# - [if] a live export is saved before it is validated [then] one malformed answer
#   replaces the last good export and the next outage serves a poisoned library
def test_a_malformed_live_export_never_replaces_the_saved_one(world: World) -> None:
    _lend(world)
    library = f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library"
    assert world.borrower.get(library).status_code == 200
    saved = cache.cache_root(world.borrower_data) / LENDER_ID / "export.json"
    good = saved.read_bytes()
    bad = {"lender_id": LENDER_ID, "name": "x", "tracks": [{"stable_id": SID_A, "bpm": "fast"}], "playlists": []}
    door = _audio_door("application/json", json.dumps(bad).encode())
    try:
        world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{door.server_address[1]}"})
        refused = world.borrower.get(library)
        assert refused.status_code == 502 and refused.json()["detail"]["code"] == "VUSB_EXPORT_MALFORMED", refused.text
    finally:
        door.shutdown()
        door.server_close()
    assert saved.read_bytes() == good, "the last good export is kept"


# - [if] offline presence counts only cached audio [then] a track the borrower owns (dedup,
#   no cache copy) grays out once the peer is gone though it would play; and [if] it counts
#   owned audio alone [then] a row is advertised whose lender analysis cannot be fetched
def test_an_owned_track_stays_loadable_offline(world: World) -> None:
    _lend(world)
    world.borrower.app.state.analysis_db_path = world.lender_state  # the borrower owns SONG_A and SONG_B
    library = f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library"
    assert world.borrower.get(library).json()["peer_reachable"] is True
    track_a = world.peer_track(SID_A)
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_a}/anlz").status_code == 200  # A's analysis, while live
    world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{_free_port()}"})
    offline = world.borrower.get(library).json()
    assert offline["peer_reachable"] is False
    # B is owned too, but its lender analysis was never cached: not advertised as loadable.
    assert {t["id"]: t["file_present"] for t in offline["tracks"]} == {track_a: True, world.peer_track(SID_B): False}
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_a}/anlz").status_code == 200, (
        "the load's analysis comes from the cache"
    )
    audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_a}/audio")
    assert audio.status_code == 200 and audio.headers["x-audio-source"] == "library-dedup"
    world.borrower.app.state.analysis_db_path = world.borrower_state  # control: owning nothing, nothing is present
    assert not any(t["file_present"] for t in world.borrower.get(library).json()["tracks"])


# - [if] the dedup path serves whatever type the owned file has [then] a non-audio file
#   with a matching hash is served from this engine's origin. (Today the resolver itself
#   only returns AUDIO_MEDIA_TYPES, so this proves the end-to-end property; the route's own
#   audio/* check is the second fence, for a resolver that ever widens its map.)
def test_a_non_audio_owned_copy_is_not_served_by_dedup(world: World, tmp_path: Path) -> None:
    _lend(world)
    page = tmp_path / "same-bytes.html"
    page.write_bytes(SONG_A.read_bytes())  # SONG_A's exact bytes and hash, as a page
    owned_sid = "f" * 40
    owned_state = tmp_path / "owned" / "state" / "state.db"
    _seed_state(owned_state, {owned_sid: page})  # the borrower's hashes: only this row
    # resolve_playable_audio reads rb_config.STATE_DB (the lender's db in this fixture), so
    # the same row goes there too: the owned copy really resolves, as a .html file.
    conn = state_db.open_rw(world.lender_state)
    try:
        machine_id = sync_stamp.ensure_local_machine(conn)
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, file_path, content_hash, created_at, updated_at) "
            "VALUES (?, 'inferred', 210000, ?, ?, '2026-01-01', '2026-01-01')",
            (owned_sid, str(page), _sha(page)),
        )
        conn.execute(
            "INSERT INTO track_locations(stable_id, machine_id, kind, role, file_path, available, content_hash, "
            "created_at, updated_at) VALUES (?, ?, 'local', 'primary', ?, 1, ?, '2026-01-01', '2026-01-01')",
            (owned_sid, machine_id, str(page), _sha(page)),
        )
        conn.commit()
    finally:
        conn.close()
    world.borrower.app.state.analysis_db_path = owned_state
    audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/audio")
    assert audio.status_code == 200 and audio.headers["x-audio-source"] == "peer-usb-cache", audio.headers
    assert audio.headers["content-type"].startswith("audio/")


def test_persisted_text_uses_lf_newlines(tmp_path: Path) -> None:
    path = tmp_path / "lender_id"
    peer_usb.atomic_write_text(path, "abc\ndef\n")
    assert path.read_bytes() == b"abc\ndef\n"


# ---------------------------------------------------------------- review round 2 (PR #6357, Sol + Codex at 3a767ca2f)


# - [if] the meta sidecar is written outside the download's reservation [then] a download
#   that fills its reservation leaves the cache over the cap
def test_a_completed_download_and_its_sidecar_fit_the_cap(world: World, tmp_path: Path) -> None:
    _lend(world)
    size = SONG_A.stat().st_size
    url = f"{world.lender_url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio"
    tight = size + 10  # room for the audio, not for audio.meta.json
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        cache.ensure_audio(
            tmp_path / "tight", LENDER_ID, SID_A, peer=lambda: (url, {}), hashes=[], size_bytes=size, max_bytes=tight
        )
    assert raised.value.code == "VUSB_FILE_TOO_LARGE", "refused, not cached and then left over the cap"
    assert cache.status(tmp_path / "tight", tight)["bytes"] <= tight
    roomy = size + cache.META_RESERVE_BYTES  # control: with the sidecar's headroom it is cached, inside the cap
    got = cache.ensure_audio(
        tmp_path / "roomy", LENDER_ID, SID_A, peer=lambda: (url, {}), hashes=[], size_bytes=size, max_bytes=roomy
    )
    assert got.size == size and cache.status(tmp_path / "roomy", roomy)["bytes"] <= roomy


# - [if] dedup keeps one arbitrary local row per hash [then] an offline first copy hides
#   a playable second one and the track is downloaded anyway
def test_dedup_tries_every_owned_copy_of_a_hash(world: World, tmp_path: Path) -> None:
    _lend(world)
    gone = tmp_path / "gone.mp3"
    gone.write_bytes(b"placeholder")
    owned_state = tmp_path / "owned" / "state" / "state.db"
    _seed_state(owned_state, {"e" * 40: gone})  # first row: SONG_A's hash, file gone
    gone.unlink()
    conn = state_db.open_rw(owned_state)
    try:
        conn.execute("UPDATE tracks SET content_hash = ? WHERE stable_id = ?", (_sha(SONG_A), "e" * 40))
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, file_path, content_hash, created_at, updated_at) "
            "VALUES (?, 'inferred', 210000, ?, ?, '2026-01-01', '2026-01-01')",
            (SID_A, str(SONG_A), _sha(SONG_A)),  # second row: the same hash, playable (resolves in STATE_DB)
        )
        conn.commit()
    finally:
        conn.close()
    world.borrower.app.state.analysis_db_path = owned_state
    audio = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/audio")
    assert audio.status_code == 200 and audio.headers["x-audio-source"] == "library-dedup", audio.headers
    assert world.borrower.get("/api/v1/b2b/usb/cache").json()["entries"] == 0


# - [if] a playlist member is not a string [then] the stable-id regex raises TypeError and
#   the library answers an untyped 500 instead of VUSB_EXPORT_MALFORMED
@pytest.mark.parametrize("member", [7, True, None])
def test_a_non_string_playlist_member_is_a_malformed_export(member: Any) -> None:
    export: dict[str, Any] = {
        "lender_id": LENDER_ID,
        "name": "x",
        "tracks": [_row(SID_A)],
        "playlists": [{"name": "p", "track_ids": [member]}],
        "counts": {"playlists": 1, "tracks": 1},
        "revision": "r1",
    }
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.validate_export(export)
    assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    export["playlists"][0]["track_ids"] = [SID_A]
    peer_usb.validate_export(export)  # control


# - [if] clearing the cache ignores transfers in flight [then] it deletes a .part under a
#   download (a failed load, or a failed clear on Windows)
def test_clearing_the_cache_waits_for_downloads_in_flight(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, "busy")
    with cache._admitted(root, entry, 100, 10_000):
        (entry / "audio.part").write_bytes(b"x" * 50)
        with pytest.raises(peer_usb.PeerUsbError) as raised:
            cache.clear(root)
        assert raised.value.code == "VUSB_DOWNLOAD_IN_PROGRESS"
        assert (entry / "audio.part").exists()
    cache.clear(root)  # control: with nothing in flight the clear goes through
    assert not root.exists()


# ---------------------------------------------------------------- review round 3 (PR #6357, Sol + Codex at 5dbc4c8ab)


# - [if] an export's stated counts are not checked [then] a drifted export (counts missing
#   or disagreeing with its arrays) replaces the last good one
@pytest.mark.parametrize(
    "counts", [None, {"playlists": 1}, {"playlists": 1, "tracks": 5}, {"playlists": 2, "tracks": 1}]
)
def test_export_counts_must_match_what_it_carries(counts: Any) -> None:
    export: dict[str, Any] = {
        "lender_id": LENDER_ID,
        "name": "x",
        "tracks": [_row(SID_A)],
        "playlists": [{"name": "p", "track_ids": [SID_A]}],
        "revision": "r1",
    }
    if counts is not None:
        export["counts"] = counts
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.validate_export(export)
    assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    export["counts"] = {"playlists": 1, "tracks": 1}
    peer_usb.validate_export(export)  # control


# - [if] eviction passes run concurrently [then] two pick the same victim and the second
#   rmtree raises FileNotFoundError (a 500 on an otherwise good request)
def test_eviction_passes_are_serialized(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, "old")
    entry.mkdir(parents=True)
    (entry / "audio").write_bytes(b"x" * 100)
    done = threading.Event()
    with cache._EVICT_LOCK:
        worker = threading.Thread(target=lambda: (cache.evict(root, 10), done.set()), daemon=True)
        worker.start()
        assert not done.wait(0.3), "a second pass waits for the one in progress"
        assert entry.exists()
    assert done.wait(5) and not entry.exists()  # control: released, it runs and evicts


# ---------------------------------------------------------------- review round 4 (PR #6357, Sol + Codex at e4228e5bb)


# - [if] a 404 audio answer's body is read whole [then] a hostile peer declaring a huge or
#   dripping body pins the worker past every cap and deadline
def test_a_404_audio_answer_is_refused_without_reading_its_body(tmp_path: Path) -> None:
    class Door(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(10 * 1024**3))
            self.end_headers()
            self.wfile.write(b"n")
            self.wfile.flush()
            time.sleep(20)  # the rest never comes

        def log_message(self, format: str, *args: object) -> None:
            return

    door = ThreadingHTTPServer(("127.0.0.1", 0), Door)
    door.daemon_threads = True
    threading.Thread(target=door.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{door.server_address[1]}/api/v1/b2b/usb/export/tracks/x/audio"
    started = time.monotonic()
    try:
        with pytest.raises(peer_usb.PeerUsbError) as raised:
            cache.ensure_audio(tmp_path / "cache", LENDER_ID, "x", peer=lambda: (url, {}), hashes=[], size_bytes=None)
    finally:
        door.shutdown()
        door.server_close()
    assert raised.value.code == "VUSB_NOT_SHARED"
    assert time.monotonic() - started < 10, "refused on the status line, not after draining the body"


# - [if] a lent playlist holds a member whose id cannot travel (spotify-pending:<sha1>)
#   [then] the whole export is refused as malformed and the stick will not open
def test_an_unlendable_member_is_left_out_not_fatal(world: World) -> None:
    pending = "spotify-pending:" + "9" * 40
    conn = state_db.open_rw(world.lender_state)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, created_at, updated_at) "
            "VALUES (?, 'inferred', 'Pending', '2026-01-01', '2026-01-01')",
            (pending,),
        )
        conn.execute(
            "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES ('pl-lent', ?, 9)", (pending,)
        )
        conn.commit()
    finally:
        conn.close()
    _lend(world)
    with world.lent() as lender:
        export = lender.get("/api/v1/b2b/usb/export").json()
        summary = lender.get("/api/v1/b2b/usb/export?summary=1").json()
    assert [t["stable_id"] for t in export["tracks"]] == [SID_A, SID_B]
    assert export["playlists"][0]["track_ids"] == [SID_A, SID_B]
    assert export["counts"] == summary["counts"] == {"playlists": 1, "tracks": 2}
    library = world.borrower.get(f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library")
    assert library.status_code == 200 and library.json()["counts"]["tracks"] == 2, library.text


# - [if] a JSON write ignores what downloads in flight reserved [then] it takes their bytes
#   and the finished download leaves the cache over the cap
def test_a_json_write_respects_download_reservations(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    busy = cache.entry_dir(root, LENDER_ID, "busy")
    other = cache.entry_dir(root, LENDER_ID, "other")
    other.mkdir(parents=True)
    with cache._admitted(root, busy, 6000, 10_000):
        with pytest.raises(peer_usb.PeerUsbError) as raised:
            cache.write_json_capped(root, other / "anlz-1.json", {"pad": "y" * 4000}, max_bytes=10_000)
        assert raised.value.code == "VUSB_CACHE_FULL"
        assert not (other / "anlz-1.json").exists()
        cache.write_json_capped(
            root, other / "anlz-2.json", {"pad": "y" * 1000}, max_bytes=10_000
        )  # control: what fits
    cache.write_json_capped(root, other / "anlz-1.json", {"pad": "y" * 4000}, max_bytes=10_000)  # released: fits now


# - [if] a served cache file holds no lease [then] eviction or a clear deletes it before or
#   while the response streams it
def test_a_leased_entry_is_never_evicted_or_cleared(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, "served")
    entry.mkdir(parents=True)
    (entry / "audio").write_bytes(b"x" * 100)
    cache.write_json(
        entry / "audio.meta.json", {"media_type": "audio/mpeg", "size": 100, "sha256": "0", "verified": False}
    )
    audio = cache.lease(entry)
    assert audio is not None
    try:
        assert cache.evict(root, 10) == [] and entry.exists()
        with pytest.raises(peer_usb.PeerUsbError) as raised:
            cache.clear(root)
        assert raised.value.code == "VUSB_CACHE_IN_USE"
    finally:
        cache.release(entry)
    assert cache.evict(root, 10) == [entry.resolve()]  # control: released, it goes


def test_serving_a_cached_track_releases_its_lease(world: World) -> None:
    _lend(world)
    track_id = world.peer_track(SID_A)
    assert world.borrower.post(f"/api/v1/b2b/usb/tracks/{track_id}/fetch").status_code == 200
    for method in ("GET", "HEAD"):
        response = world.borrower.request(method, f"/api/v1/b2b/usb/tracks/{track_id}/audio")
        assert response.status_code == 200, (method, response.text)
    unsatisfiable = world.borrower.get(
        f"/api/v1/b2b/usb/tracks/{track_id}/audio", headers={"Range": "bytes=999999999-"}
    )
    assert unsatisfiable.status_code == 416
    assert not cache._LEASES, "every response, sent or refused, released its lease"
    cleared = world.borrower.delete("/api/v1/b2b/usb/cache")
    assert cleared.status_code == 200 and cleared.json()["cleared_entries"] == 1


# ---------------------------------------------------------------- review round 5 (PR #6357, Sol + Codex at 2b8696be0)


# - [if] eviction resolves a symlinked entry [then] it rmtrees the link's target outside the cache
def test_eviction_never_follows_a_symlink_out_of_the_cache(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"k" * 500)
    (root / LENDER_ID).mkdir(parents=True)
    (root / LENDER_ID / "linked").symlink_to(outside, target_is_directory=True)
    (root / "eeeeeeeeeeee").symlink_to(outside, target_is_directory=True)  # a whole "lender" dir
    real = cache.entry_dir(root, LENDER_ID, "real")
    real.mkdir()
    (real / "audio").write_bytes(b"x" * 100)
    (root / "ffffffffffff").mkdir()
    (root / "ffffffffffff" / "export.json").write_bytes(b"e" * 100)  # a real orphan lender: the last-resort pass runs
    evicted = cache.evict(root, 0)
    assert (outside / "keep.txt").exists(), "nothing outside the cache is ever deleted"
    assert real.resolve() in evicted and (root / "ffffffffffff").resolve() in evicted  # control: real entries still go


# - [if] a hashless partial is resumed [then] a lender file changed between attempts is
#   spliced (old prefix, new tail) and cached as playable audio
def test_a_hashless_partial_restarts_instead_of_resuming(world: World, tmp_path: Path) -> None:
    _lend(world)
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, SID_A)
    entry.mkdir(parents=True)
    (entry / "audio.part").write_bytes(b"Z" * 1000)  # a prefix of some OTHER version of the file
    url = f"{world.lender_url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio"
    got = cache.ensure_audio(root, LENDER_ID, SID_A, peer=lambda: (url, {}), hashes=[], size_bytes=None)
    assert got.verified is False and got.path.read_bytes() == SONG_A.read_bytes(), (
        "the whole current file, never a splice"
    )


@pytest.mark.parametrize("dup", [True, False])
def test_an_export_repeating_a_stable_id_is_malformed(dup: bool) -> None:
    tracks = [_row(SID_A), _row(SID_A if dup else SID_B)]
    export: dict[str, Any] = {
        "lender_id": LENDER_ID,
        "name": "x",
        "tracks": tracks,
        "playlists": [{"name": "p", "track_ids": [SID_A]}],
        "counts": {"playlists": 1, "tracks": 2},
        "revision": "r1",
    }
    if dup:
        with pytest.raises(peer_usb.PeerUsbError) as raised:
            peer_usb.validate_export(export)
        assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    elif not dup:
        peer_usb.validate_export(export)  # control: distinct ids pass


# - [if] a cached row's lender is not re-checked before a new transfer [then] after the
#   peer changes, lender A's track id fetches lender B's bytes into A's cache
def test_a_new_transfer_refuses_a_different_lender(world: World) -> None:
    _lend(world)
    track_id = world.peer_track(SID_A)
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}").status_code == 200  # A's row is cached
    other = {"lender_id": "0" * 12, "name": "someone else", "counts": {"playlists": 1, "tracks": 1}, "revision": "r1"}
    door = _audio_door("application/json", json.dumps(other).encode())
    try:
        world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{door.server_address[1]}"})
        for path in (f"/api/v1/b2b/usb/tracks/{track_id}/audio", f"/api/v1/b2b/usb/tracks/{track_id}/anlz"):
            refused = world.borrower.get(path)
            assert refused.status_code == 409 and refused.json()["detail"]["code"] == "VUSB_PEER_CHANGED", (
                path,
                refused.text,
            )
    finally:
        door.shutdown()
        door.server_close()
    assert world.borrower.get("/api/v1/b2b/usb/cache").json()["entries"] == 0, (
        "nothing of the other lender's was cached"
    )
    world.borrower.put("/api/v1/b2b/peer", json={"url": world.lender_url})  # control: the right lender serves it
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/audio").status_code == 200


# - [if] an unreachable peer lists no stick [then] the UI cannot browse the last export or
#   load its cached tracks, though the library route serves them
def test_the_last_peer_stick_stays_listed_while_unreachable(world: World) -> None:
    _lend(world)
    assert world.borrower.get(f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library").status_code == 200  # export saved
    world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{_free_port()}"})
    volumes = world.borrower.get("/api/v1/b2b/usb/volumes").json()
    assert volumes["reason"] == "peer_unreachable"
    assert [(v["id"], v["tracks"]) for v in volumes["volumes"]] == [(f"peer:{LENDER_ID}", 2)]
    assert world.borrower.delete("/api/v1/b2b/usb/cache").status_code == 200  # control: no export seen, no stick
    assert world.borrower.get("/api/v1/b2b/usb/volumes").json()["volumes"] == []


# ---------------------------------------------------------------- review round 6 (PR #6357, Sol + Codex at 9bb349481)


# - [if] a symlinked cache root is followed [then] eviction deletes */* dirs wherever it points
def test_a_symlinked_cache_root_is_refused(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "aaaaaaaaaaaa" / "bystander").mkdir(parents=True)
    (elsewhere / "aaaaaaaaaaaa" / "bystander" / "f").write_bytes(b"x" * 100)
    root = tmp_path / "cache"
    root.symlink_to(elsewhere, target_is_directory=True)
    export = root / "bbbbbbbbbbbb" / "export.json"
    for call in (
        lambda: cache.evict(root, 0),
        lambda: cache.clear(root),
        lambda: cache.entry_dir(root, LENDER_ID, "x"),
        lambda: cache.write_json_capped(root, export, {"x": 1}),
    ):
        with pytest.raises(peer_usb.PeerUsbError) as raised:
            call()
        assert raised.value.code == "VUSB_CACHE_ROOT_SYMLINK"
    assert (elsewhere / "aaaaaaaaaaaa" / "bystander" / "f").exists()
    assert not (elsewhere / "bbbbbbbbbbbb").exists(), "nothing was written through the link"
    assert cache.evict(elsewhere, 1000) == []  # control: the real directory itself is usable


# - [if] a cached sidecar is trusted as written [then] a stale or malformed one serves the
#   bytes as text/html (or the wrong size) from the engine origin
@pytest.mark.parametrize(
    "meta",
    [
        {"media_type": "text/html", "verified": False},
        {"media_type": "audio/mpeg", "verified": "yes"},
        {"media_type": "audio/mpeg", "verified": False, "size": 1},
    ],
)
def test_a_bad_sidecar_is_not_cached_audio(world: World, tmp_path: Path, meta: dict[str, Any]) -> None:
    _lend(world)
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, SID_A)
    entry.mkdir(parents=True)
    (entry / "audio").write_bytes(b"<script>stale</script>")
    cache.write_json(entry / "audio.meta.json", {"size": len(b"<script>stale</script>"), **meta, "sha256": "0"})
    assert cache.cached_audio(entry) is None
    url = f"{world.lender_url}/api/v1/b2b/usb/export/tracks/{SID_A}/audio"
    got = cache.ensure_audio(root, LENDER_ID, SID_A, peer=lambda: (url, {}), hashes=[], size_bytes=None)
    assert got.media_type.startswith("audio/") and got.path.read_bytes() == SONG_A.read_bytes()
    assert cache.cached_audio(entry) == got  # control: the fresh pair is cached audio


# - [if] eviction ranks entries by their newest file [then] a row or anlz write makes an
#   unplayed track look recently served and a played one is evicted first
def test_eviction_ranks_by_when_the_audio_was_served(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    played, unplayed = cache.entry_dir(root, LENDER_ID, "played"), cache.entry_dir(root, LENDER_ID, "unplayed")
    for entry, audio_at in ((played, 2000), (unplayed, 1000)):
        entry.mkdir(parents=True)
        (entry / "audio").write_bytes(b"x" * 100)
        os.utime(entry / "audio", (audio_at, audio_at))
    (unplayed / "anlz-1.json").write_bytes(b"{}")
    os.utime(unplayed / "anlz-1.json", (3000, 3000))  # its analysis was read most recently
    assert cache.evict(root, 150) == [unplayed.resolve()], "the track served longest ago goes first"


# - [if] an empty entry dir counts as a cached track [then] a lender whose tracks all failed
#   keeps its export past the cap forever
def test_an_empty_entry_dir_does_not_shield_a_lenders_export(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    (root / "aaaaaaaaaaaa" / "refused-download").mkdir(parents=True)  # left empty by a refused download
    (root / "aaaaaaaaaaaa" / "export.json").write_bytes(b"e" * 400)
    kept = cache.entry_dir(root, "bbbbbbbbbbbb", "kept")
    kept.mkdir(parents=True)
    (kept / "audio").write_bytes(b"x" * 100)
    (root / "bbbbbbbbbbbb" / "export.json").write_bytes(b"e" * 400)
    assert cache.evict(root, 600, keep=kept) == [(root / "aaaaaaaaaaaa").resolve()]
    assert (root / "bbbbbbbbbbbb" / "export.json").exists()  # control: a lender with a cached track keeps it


@pytest.mark.parametrize(
    "field,value", [("rating", 6), ("rating", -1), ("bpm", float("nan")), ("bpm", float("inf")), ("duration_s", -3.0)]
)
def test_out_of_range_row_values_are_malformed(field: str, value: Any) -> None:
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.validate_track_row(_row(SID_A, **{field: value}), "row")
    assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    peer_usb.validate_track_row(_row(SID_A, rating=5, bpm=128.0, duration_s=0.0), "row")  # control


# ---------------------------------------------------------------- review round 7 (PR #6357, Sol + Codex at 688519725)


# - [if] size_bytes and hashes describe tracks.file_path while the audio route serves the
#   resolver's pick [then] a valid lent track is refused (too large, or a false mismatch)
def test_export_metadata_describes_the_file_the_audio_route_serves(world: World, tmp_path: Path) -> None:
    other = tmp_path / "other-copy.mp3"
    other.write_bytes(SONG_B.read_bytes())  # a different, playable file the resolver will pick
    conn = state_db.open_rw(world.lender_state)
    try:
        conn.execute(
            "UPDATE track_locations SET file_path = ?, content_hash = ? WHERE stable_id = ?",
            (str(other), _sha(other), SID_A),
        )
        conn.commit()
    finally:
        conn.close()
    _lend(world)
    with world.lent() as lender:
        rows = {t["stable_id"]: t for t in lender.get("/api/v1/b2b/usb/export").json()["tracks"]}
        served = lender.get(f"/api/v1/b2b/usb/export/tracks/{SID_A}/audio")
    assert served.content == other.read_bytes(), "precondition: the route serves the other copy"
    assert rows[SID_A]["size_bytes"] == other.stat().st_size
    assert rows[SID_A]["content_hash"] is None and rows[SID_A]["audio_hash"] is None, (
        "the row file's hashes are withheld"
    )
    assert rows[SID_B]["size_bytes"] == SONG_B.stat().st_size and rows[SID_B]["content_hash"] == _sha(SONG_B)  # control
    loaded = world.borrower.get(f"/api/v1/b2b/usb/tracks/{world.peer_track(SID_A)}/audio")
    assert loaded.status_code == 200 and loaded.content == other.read_bytes()


# - [if] the revision ignores membership [then] swapping one lent track for another (same
#   counts) leaves an open peer tree on the old manifest
def test_the_lend_revision_moves_on_a_same_count_change(world: World) -> None:
    _lend(world)
    with world.lent() as lender:
        before = lender.get("/api/v1/b2b/usb/export?summary=1").json()["revision"]
        conn = state_db.open_rw(world.lender_state)
        try:
            conn.execute(
                "UPDATE playlist_memberships SET position = 5 WHERE playlist_id = 'pl-lent' AND stable_id = ?", (SID_A,)
            )
            conn.commit()
        finally:
            conn.close()
        after = lender.get("/api/v1/b2b/usb/export?summary=1").json()
        again = lender.get("/api/v1/b2b/usb/export?summary=1").json()["revision"]
    assert after["counts"] == {"playlists": 1, "tracks": 2} and after["revision"] != before
    assert again == after["revision"]  # control: no change, same revision
    volume = world.borrower.get("/api/v1/b2b/usb/volumes").json()["volumes"][0]
    assert volume["revision"] == after["revision"]


# - [if] the peer JSON read has only a per-read timeout [then] a peer dripping a byte under
#   each read timeout pins a borrower worker indefinitely
def test_a_dripping_peer_json_answer_hits_a_whole_answer_deadline(world: World) -> None:
    # 400 bytes at one per 0.1 s is a 40 s answer, every read well under the 5 s read
    # timeout; the whole-answer budget (4 x 5 s) ends it at about 20 s.
    door = _audio_door(
        "application/json", b'{"lender_id": "' + LENDER_ID.encode() + b'"' + b" " * 400 + b"}", drip_s=0.1
    )
    started = time.monotonic()
    try:
        world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{door.server_address[1]}"})
        volumes = world.borrower.get("/api/v1/b2b/usb/volumes").json()
    finally:
        door.shutdown()
        door.server_close()
    assert volumes["reason"] == "peer_unreachable" and "took over" in volumes["message"], volumes
    assert time.monotonic() - started < 30


# ---------------------------------------------------------------- review round 8 (PR #6357, Sol + Codex at ea54aca58)


# - [if] the peer body is decoded leniently [then] invalid UTF-8 becomes valid JSON with
#   replacement characters and is cached as a real export (or an uncaught 500)
def test_a_peer_body_that_is_not_utf8_is_malformed(world: World) -> None:
    door = _audio_door("application/json", b'{"lender_id": "' + LENDER_ID.encode() + b'", "name": "\xff\xfe"}')
    try:
        world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{door.server_address[1]}"})
        volumes = world.borrower.get("/api/v1/b2b/usb/volumes").json()
    finally:
        door.shutdown()
        door.server_close()
    assert volumes["reason"] == "VUSB_EXPORT_MALFORMED" and "UnicodeDecodeError" in volumes["message"], volumes


@pytest.mark.parametrize("counts", [{"playlists": -1, "tracks": 2}, {"playlists": 1, "tracks": -2}])
def test_a_summary_with_negative_counts_is_malformed(counts: dict[str, int]) -> None:
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        peer_usb.validate_export_summary({"name": "x", "revision": "r1", "counts": counts})
    assert raised.value.code == "VUSB_EXPORT_MALFORMED"
    peer_usb.validate_export_summary(
        {"name": "x", "revision": "r1", "counts": {"playlists": 0, "tracks": 0}}
    )  # control


# - [if] malformed cues become eight empty slots [then] lender contract drift reads as a
#   track with no cues
@pytest.mark.parametrize("cues", ["nope", [1, 2], {"a": 1}])
def test_malformed_lender_cues_are_refused(world: World, cues: Any) -> None:
    _lend(world)
    track_id = world.peer_track(SID_A)
    path = (
        cache.entry_dir(cache.cache_root(world.borrower_data), LENDER_ID, SID_A)
        / f"anlz-{runtime_policy.ANLZ_POINTS_MIN}.json"
    )
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/hot-cues").status_code == 200  # control: real payload
    doc = json.loads(path.read_text())
    doc["cues"] = cues
    path.write_text(json.dumps(doc))
    refused = world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_id}/hot-cues")
    assert refused.status_code == 502 and refused.json()["detail"]["code"] == "VUSB_EXPORT_MALFORMED", refused.text


# ---------------------------------------------------------------- review round 9 (PR #6357, Sol + Codex at 7d5d3a7e9)


def test_a_symlinked_lender_dir_is_never_written_through(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / LENDER_ID).symlink_to(outside, target_is_directory=True)
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        cache.write_json_capped(root, root / LENDER_ID / "export.json", {"x": 1})
    assert raised.value.code == "VUSB_CACHE_ROOT_SYMLINK"
    assert list(outside.iterdir()) == []
    cache.write_json_capped(root, root / "bbbbbbbbbbbb" / "export.json", {"x": 1})  # control: a real dir is written
    assert (root / "bbbbbbbbbbbb" / "export.json").exists()


def test_a_symlinked_audio_file_is_not_cached_audio(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    entry = cache.entry_dir(root, LENDER_ID, "linked")
    entry.mkdir(parents=True)
    secret = tmp_path / "secret.bin"
    secret.write_bytes(b"s" * 50)
    (entry / "audio").symlink_to(secret)
    cache.write_json(
        entry / "audio.meta.json", {"media_type": "audio/mpeg", "size": 50, "sha256": "0", "verified": False}
    )
    assert cache.cached_audio(entry) is None
    (entry / "audio").unlink()
    (entry / "audio").write_bytes(b"s" * 50)
    assert cache.cached_audio(entry) is not None  # control: the same pair as a real file is cached


def test_cached_audio_without_its_analysis_is_absent_offline(world: World) -> None:
    _lend(world)
    library = f"/api/v1/b2b/usb/volumes/peer:{LENDER_ID}/library"
    assert world.borrower.get(library).status_code == 200
    track_a, track_b = world.peer_track(SID_A), world.peer_track(SID_B)
    assert world.borrower.get(f"/api/v1/b2b/usb/tracks/{track_a}/audio").status_code == 200  # audio only
    assert world.borrower.post(f"/api/v1/b2b/usb/tracks/{track_b}/fetch").status_code == 200  # audio and analysis
    world.borrower.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{_free_port()}"})
    offline = {t["id"]: t["file_present"] for t in world.borrower.get(library).json()["tracks"]}
    assert offline == {track_a: False, track_b: True}


def test_a_disk_full_finish_is_a_typed_cache_write_failure(tmp_path: Path) -> None:
    entry = tmp_path / "entry"
    entry.mkdir()
    part = entry / "audio.part"
    part.write_bytes(b"x" * 10)
    (entry / "audio").mkdir()  # os.replace onto a directory fails with an OSError, as a full disk would
    with pytest.raises(peer_usb.PeerUsbError) as raised:
        cache_download._finalize(
            entry, part, {"media_type": "audio/mpeg", "size": 10, "sha256": "0", "verified": False}
        )
    assert raised.value.code == "VUSB_CACHE_WRITE_FAILED"
    assert not part.exists() and not (entry / "audio.meta.json").exists()
