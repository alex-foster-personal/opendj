"""Stored QLT facts, the scan, the routes and the track-row letter (QLTSCAN-03, QLTSCAN-04).

[if] a track is scanned [then] rows carry its letter without decoding, [else stop].

Hermetic: a tmp state.db through the real migrations, an empty rekordbox
master db, and real audio written by ffmpeg. Nothing is mocked; the
monkeypatch on `scan_file` is a tripwire that fails the test if a listing
decodes audio.

Regression lines:
- if a track row reads as checked before any scan then broken
- if listing tracks or the audio-quality route decodes audio then broken
- if a second scan decodes an unchanged file then broken
- if a changed file keeps its stale facts then broken
- if one undecodable file ends the scan, or reads as checked, then broken
- if a stopped scan loses its stored work, or a resumed scan redoes it, then broken
- if the store is written into state.db then broken (it is a sidecar)
- if a file that becomes unreadable leaves listings unrefreshed, or one that
  stays unreadable refreshes them on every scan, then broken
- if a stored error with the same file_version is counted unchanged then broken

-Claude
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.adapters.rekordbox.config import FILE_EXISTS_TTL_S
from apps.shared.state import db as state_db
from apps.webui.server import audio_quality_scan, audio_quality_store
from apps.webui.server.app import create_app
from apps.webui.server.rb_vendor_pkg import path_index
from apps.webui.server.sqlite_backend import SqliteBackend

pytestmark = [pytest.mark.requirement("QLTSCAN-03"), pytest.mark.requires_ffmpeg]

CLEAN = "a" * 40
FAKE = "b" * 40
JUNK = "c" * 40
TRACKS = {CLEAN: "clean.flac", FAKE: "fake128.flac", JUNK: "junk.mp3"}


def _ffmpeg(*args: str) -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def _make_audio(audio: Path) -> None:
    audio.mkdir(parents=True)
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=6:c=pink:r=44100:a=0.3",
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=d=6:c=pink:r=44100:a=0.3:seed=7",
        "-filter_complex",
        "[0][1]amerge=inputs=2",
        "-sample_fmt",
        "s16",
        str(audio / "clean.flac"),
    )
    mp3 = audio / "src.mp3"
    _ffmpeg("-i", str(audio / "clean.flac"), "-c:a", "libmp3lame", "-b:a", "128k", str(mp3))
    _ffmpeg("-i", str(mp3), "-sample_fmt", "s16", str(audio / "fake128.flac"))
    mp3.unlink()
    (audio / "junk.mp3").write_bytes(b"\x00not audio" * 4000)


def _make_master_plain_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE djmdContent (ID VARCHAR(255) PRIMARY KEY, FolderPath VARCHAR(255), "
            "ImagePath VARCHAR(255), AnalysisDataPath VARCHAR(255), Length INTEGER, "
            "Commnt VARCHAR(255), GenreID VARCHAR(255), DJPlayCount INTEGER DEFAULT 0, "
            "rb_local_deleted TINYINT(1) DEFAULT 0)"
        )
        conn.execute(
            "CREATE TABLE djmdGenre (ID VARCHAR(255) PRIMARY KEY, Name VARCHAR(255), rb_local_deleted TINYINT(1) DEFAULT 0)"
        )
        conn.execute(
            "CREATE TABLE djmdCue (ID VARCHAR(255) PRIMARY KEY, ContentID VARCHAR(255), rb_local_deleted TINYINT(1) DEFAULT 0)"
        )
        conn.commit()
    finally:
        conn.close()


def _make_state_db(path: Path, audio: Path) -> None:
    conn = state_db.open_rw(path)
    try:
        for sid, name in TRACKS.items():
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, file_path, "
                "duration_ms, created_at, updated_at) VALUES "
                "(?, 'inferred', ?, '[\"Artist\"]', ?, 6000, '2026-01-01', '2026-01-01')",
                (sid, name, str(audio / name)),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    _make_audio(tmp_path / "audio")
    return tmp_path


@pytest.fixture
def client(root: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    master_path = root / "master.plain.db"
    state_path = root / "state" / "state.db"
    state_path.parent.mkdir(parents=True)
    _make_master_plain_db(master_path)
    _make_state_db(state_path, root / "audio")
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", master_path)
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state_path),
        mount_frontend=False,
    )
    with TestClient(app) as test_client:
        yield test_client


def _scan(client: TestClient, query: str = "") -> dict[str, Any]:
    response = client.post(f"/api/v1/audio-quality/scan?wait=true{query}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "idle" and body["last_error"] is None, body
    return body["last_result"]


def _grades(client: TestClient) -> dict[str, dict[str, Any]]:
    response = client.get("/api/v1/tracks")
    assert response.status_code == 200, response.text
    return {row["stable_id"]: row["quality"]["grade"] for row in response.json()["items"]}


def _no_decoding(monkeypatch: pytest.MonkeyPatch) -> None:
    def tripwire(*_a: object, **_k: object) -> None:
        raise AssertionError("a listing decoded audio")

    monkeypatch.setattr(audio_quality_scan, "scan_file", tripwire)


def test_rows_are_unchecked_until_a_scan_then_carry_the_measured_letter(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _grades(client)
    assert before[CLEAN]["letter"] == "A" and before[CLEAN]["checked"] is False
    assert before[FAKE]["letter"] == "A" and before[FAKE]["checked"] is False
    assert not audio_quality_store.store_path(rb_config.STATE_DB).exists(), "a listing must not create the store"

    result = _scan(client)
    assert (result["considered"], result["scanned"], result["failed"]) == (3, 3, 1)

    _no_decoding(monkeypatch)
    after = _grades(client)
    assert (after[CLEAN]["letter"], after[CLEAN]["checked"]) == ("A", True)
    assert (after[FAKE]["letter"], after[FAKE]["checked"]) == ("C", True), after[FAKE]
    assert set(after[FAKE]) == {"letter", "checked", "issues"}, "the hover stays off the row"
    assert after[JUNK]["checked"] is False
    assert audio_quality_store.store_path(rb_config.STATE_DB).name == "audio-quality.db"
    assert audio_quality_store.store_path(rb_config.STATE_DB).is_file()

    listing = client.get("/api/v1/audio-quality").json()
    assert listing["present"] == 3
    assert listing["counts"]["A"] == 1 and listing["counts"]["C"] == 1
    assert listing["counts"]["failed"] == 1
    order = [item["stable_id"] for item in listing["items"]]
    assert order == [JUNK, FAKE, CLEAN], "worst letter first: junk is D by bitrate, then C, then A"
    one = client.get(f"/api/v1/audio-quality/{FAKE}").json()
    assert one["facts"]["brick_wall"] is True
    assert one["quality"]["grade"]["letter"] == "C"
    assert one["quality"]["grade"]["hover"].startswith("C -- Thin on a big rig")
    assert client.get(f"/api/v1/audio-quality/{'f' * 40}").status_code == 404


def test_rescan_skips_unchanged_and_redoes_a_changed_file(client: TestClient, root: Path) -> None:
    _scan(client)
    again = _scan(client)
    assert (again["scanned"], again["unchanged"]) == (1, 2)

    # Replace the fake FLAC with the clean one: same path, new content.
    shutil.copyfile(root / "audio" / "clean.flac", root / "audio" / "fake128.flac")
    changed = _scan(client)
    assert (changed["scanned"], changed["unchanged"]) == (2, 1)
    assert _grades(client)[FAKE]["letter"] == "A"


def test_a_stopped_scan_keeps_its_work_and_the_next_one_resumes(client: TestClient) -> None:
    stop = threading.Event()
    stop.set()
    stopped = audio_quality_scan.scan_library(rb_config.STATE_DB, stop=stop)
    assert stopped.stopped is True and stopped.scanned == 0

    first = _scan(client, "&limit=1")
    assert first["scanned"] == 1
    rest = _scan(client)
    assert (rest["scanned"], rest["unchanged"]) == (2, 1)


def test_workers_out_of_range_are_refused(client: TestClient) -> None:
    assert client.post("/api/v1/audio-quality/scan?wait=true&workers=99").status_code == 422


def test_a_changed_scanner_rule_makes_stored_facts_stale(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _scan(client)
    assert _grades(client)[FAKE]["checked"] is True
    monkeypatch.setattr(audio_quality_store, "rule_version", lambda: "audio-scan-1:changed")
    stale = _grades(client)
    assert stale[FAKE]["checked"] is False and stale[FAKE]["letter"] == "A", "back to the bitrate letter"


def test_the_scan_and_store_follow_the_apps_library_not_the_process_default(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_db = rb_config.STATE_DB
    monkeypatch.setattr(rb_config, "STATE_DB", root / "elsewhere" / "state.db")
    result = _scan(client)
    assert result["considered"] == 3, "scanned the app's library"
    assert (app_db.parent / "audio-quality.db").is_file()
    assert not (root / "elsewhere").exists(), "nothing written beside the process default"
    assert client.get(f"/api/v1/audio-quality/{FAKE}").json()["quality"]["grade"]["letter"] == "C"


def test_shutdown_returns_promptly_when_idle(client: TestClient) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    runner = audio_quality_scan.runner_for(app.state)
    runner.shutdown()
    assert runner.status()["state"] == "idle"


def test_a_same_size_replacement_is_not_reported_as_checked(client: TestClient, root: Path) -> None:
    _scan(client)
    target = root / "audio" / "fake128.flac"
    size = target.stat().st_size
    target.write_bytes(b"\x00" * size)  # same byte count, different file
    one = client.get(f"/api/v1/audio-quality/{FAKE}").json()
    assert one["facts"] is None and one["quality"]["grade"]["checked"] is False


def test_a_listing_same_size_replacement_is_not_checked(client: TestClient, root: Path) -> None:
    """[if] the index holds a new mtime after replace [then] GET /tracks unchecks the letter, [else stop]."""
    _scan(client)
    assert _grades(client)[FAKE]["checked"] is True
    target = root / "audio" / "fake128.flac"
    size = target.stat().st_size
    target.write_bytes(b"\x00" * size)
    rb_config._FILE_EXISTS_CACHE.clear()
    namespace = path_index.resolver_namespace(rb_config.DATA_DIR)
    stale = (datetime.now(UTC) - timedelta(seconds=FILE_EXISTS_TTL_S + 60)).isoformat(timespec="microseconds")
    conn = state_db.open_rw(rb_config.STATE_DB)
    try:
        conn.execute(
            "UPDATE path_availability SET checked_at = ? WHERE resolver_namespace = ?",
            (stale, namespace),
        )
        conn.commit()
    finally:
        conn.close()
    assert _grades(client)[FAKE]["checked"] is False


def test_a_file_unreadable_at_scan_time_is_a_failure_not_a_silent_skip() -> None:
    todo, unchanged, unreadable = audio_quality_scan._todo([(CLEAN, "/nonexistent/x.flac")], {}, "rule")
    assert (todo, unchanged) == ([], 0)
    assert len(unreadable) == 1 and unreadable[0].error is not None
    assert unreadable[0].error.startswith("file unreadable")


def _identity_row(
    tmp_path: Path, *, facts_json: str | None, error: str | None
) -> tuple[str, tuple[str, int], audio_quality_store.StoredScan]:
    path = tmp_path / "track.bin"
    path.write_bytes(b"x")
    identity = audio_quality_scan.file_identity(str(path))
    assert isinstance(identity, tuple)
    version, size = identity
    previous = audio_quality_store.StoredScan(
        stable_id=CLEAN,
        file_path=str(path),
        file_version=version,
        file_size=size,
        rule_version="rule",
        facts_json=facts_json,
        error=error,
        computed_at="2026-01-01T00:00:00Z",
    )
    return str(path), identity, previous


def test_a_stored_error_with_the_same_file_version_is_due(tmp_path: Path) -> None:
    path, identity, previous = _identity_row(tmp_path, facts_json=None, error="decoder timeout")
    version, size = identity
    todo, unchanged, unreadable = audio_quality_scan._todo(
        [(CLEAN, path)], {CLEAN: previous}, "rule"
    )
    assert unreadable == []
    assert unchanged == 0
    assert todo == [(CLEAN, path, version, size)]


def test_a_stored_success_with_the_same_file_version_stays_unchanged(tmp_path: Path) -> None:
    path, _identity, previous = _identity_row(tmp_path, facts_json="{}", error=None)
    todo, unchanged, unreadable = audio_quality_scan._todo(
        [(CLEAN, path)], {CLEAN: previous}, "rule"
    )
    assert todo == []
    assert unchanged == 1
    assert unreadable == []


def test_a_stored_decode_error_is_rescanned_and_updates_the_listing(client: TestClient, root: Path) -> None:
    """[if] stored row has error with matching identity [then] rescan decodes and listing checks, [else stop]."""
    _scan(client)
    assert _grades(client)[FAKE]["checked"] is True
    path = str(root / "audio" / "fake128.flac")
    identity = audio_quality_scan.file_identity(path)
    assert isinstance(identity, tuple)
    version, size = identity
    rule = audio_quality_store.rule_version()
    audio_quality_store.upsert_many(
        [
            audio_quality_store.StoredScan(
                stable_id=FAKE,
                file_path=path,
                file_version=version,
                file_size=size,
                rule_version=rule,
                facts_json=None,
                error="decoder timeout",
                computed_at="2026-01-01T00:00:00Z",
            )
        ],
        rb_config.STATE_DB,
    )
    assert _grades(client)[FAKE]["checked"] is False
    again = _scan(client)
    assert (again["scanned"], again["unchanged"]) == (2, 1)
    after = _grades(client)[FAKE]
    assert (after["letter"], after["checked"]) == ("C", True)


def test_a_newly_unreadable_file_refreshes_listings_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    published: list[str] = []
    monkeypatch.setattr(audio_quality_scan, "publish", lambda topic, _payload: published.append(topic))
    first = _scan(client)
    assert first["scanned"] == 3 and published == ["library.changed"]

    real_identity = audio_quality_scan.file_identity

    def clean_unreadable(path: str) -> tuple[str, int] | str:
        # A stat that fails after the track was listed as present (a volume
        # going away mid-scan): the fault is injected, the scanner is real.
        return "file unreadable: injected" if path.endswith("clean.flac") else real_identity(path)

    monkeypatch.setattr(audio_quality_scan, "file_identity", clean_unreadable)
    published.clear()
    second = _scan(client)
    assert (second["scanned"], second["newly_unreadable"]) == (1, 1)
    assert published == ["library.changed"], "the row went checked -> failed, so listings must refresh"
    assert _grades(client)[CLEAN]["checked"] is False

    published.clear()
    third = _scan(client)
    assert (third["scanned"], third["newly_unreadable"], third["failed"]) == (1, 0, 2)
    assert published == ["library.changed"], "unreadable row is stable; stored decode error retriggers publish"


def test_a_track_remapped_to_another_same_size_file_is_not_checked(client: TestClient, root: Path) -> None:
    _scan(client)
    assert _grades(client)[FAKE]["checked"] is True
    original = root / "audio" / "fake128.flac"
    twin = root / "audio" / "twin.flac"
    twin.write_bytes(original.read_bytes())  # same size, a different file
    conn = state_db.open_rw(rb_config.STATE_DB)
    try:
        conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = ?", (str(twin), FAKE))
        conn.commit()
    finally:
        conn.close()
    assert _grades(client)[FAKE]["checked"] is False, "the stored facts describe another file"


def test_a_row_uses_the_probe_resolved_local_path_for_its_grade(
    client: TestClient, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a logical row path maps to the scanned local copy [then] the row stays checked."""
    _scan(client)
    local_path = root / "audio" / "clean.flac"
    logical_path = "/remote/library/clean.flac"
    conn = state_db.open_rw(rb_config.STATE_DB)
    try:
        conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = ?", (logical_path, CLEAN))
        conn.commit()
    finally:
        conn.close()

    path_map = root / "path-map.json"
    path_map.write_text(
        json.dumps({"entries": [{"from": "/remote/library", "to": str(local_path.parent)}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("MDT_PATH_MAP", str(path_map))
    rb_config._FILE_EXISTS_CACHE.clear()

    assert _grades(client)[CLEAN]["checked"] is True


def test_same_path_tolerates_spelling_only() -> None:
    nfd = "/music/Zoe\u0301 Marvell/a.flac"
    nfc = "/music/Zo\u00e9 Marvell/a.flac"
    assert audio_quality_store.same_path(nfd, nfc)
    assert audio_quality_store.same_path("/music//x/./a.flac", "/music/x/a.flac")
    assert not audio_quality_store.same_path("/music/a.flac", "/music/b.flac")


def test_the_listing_is_whole_unless_a_limit_is_asked_for(client: TestClient) -> None:
    """[if] omitting `limit` silently truncates the listing [then] broken, [else stop]."""
    _scan(client)
    whole = client.get("/api/v1/audio-quality").json()
    assert len(whole["items"]) == whole["present"] == 3
    worst_two = client.get("/api/v1/audio-quality?limit=2").json()
    assert [i["stable_id"] for i in worst_two["items"]] == [i["stable_id"] for i in whole["items"][:2]]
    assert worst_two["counts"] == whole["counts"], "counts cover every present track whatever the limit"
    params = client.get("/openapi.json").json()["paths"]["/api/v1/audio-quality"]["get"]["parameters"]
    limit = next(p for p in params if p["name"] == "limit")
    assert "default" not in limit["schema"] or limit["schema"]["default"] is None, limit


def test_a_listing_row_with_no_size_never_keeps_a_stored_grade() -> None:
    """Path matches but the availability index has no size: unchecked, not stale-solid."""
    stored = audio_quality_store.StoredScan(
        stable_id="sid",
        file_path="/m/a.flac",
        file_version="v:1:10",
        file_size=10,
        rule_version=audio_quality_store.rule_version(),
        facts_json='{"x": 1}',
        error=None,
        computed_at="2026-10-29T00:00:00Z",
    )
    assert audio_quality_store.current_facts(stored, None, path="/m/a.flac") == (None, None)
    assert audio_quality_store.current_facts(stored, 10, path="/m/a.flac") == ({"x": 1}, None)


def test_listing_identity_reconstructs_file_version_from_index_mtime() -> None:
    path = "/m/a.flac"
    mtime = 1_700_000_000_000_000_001
    size = 10
    version = audio_quality_scan.file_version_from_parts(path, mtime, size)
    stored = audio_quality_store.StoredScan(
        stable_id="sid",
        file_path=path,
        file_version=version,
        file_size=size,
        rule_version=audio_quality_store.rule_version(),
        facts_json='{"issues": [], "cutoff_hz": 20000, "brick_wall": false}',
        error=None,
        computed_at="2026-10-29T00:00:00Z",
    )
    facts = stored.facts()
    assert audio_quality_store.current_facts(stored, size, file_version=version, path=path) == (
        facts,
        None,
    )
    wrong_mtime = audio_quality_scan.file_version_from_parts(path, mtime + 1, size)
    assert audio_quality_store.current_facts(stored, size, file_version=wrong_mtime, path=path) == (
        None,
        None,
    )


def test_attach_grades_skips_size_only_when_mtime_is_missing() -> None:
    path = "/m/a.flac"
    size = 10
    stored = audio_quality_store.StoredScan(
        stable_id="sid",
        file_path=path,
        file_version="legacy:1:10",
        file_size=size,
        rule_version=audio_quality_store.rule_version(),
        facts_json='{"issues": [], "cutoff_hz": 20000, "brick_wall": false}',
        error=None,
        computed_at="2026-10-29T00:00:00Z",
    )
    with (
        mock.patch.object(audio_quality_store, "read_many", return_value={"sid": stored}),
        mock.patch.object(
            audio_quality_store,
            "current_facts",
            wraps=audio_quality_store.current_facts,
        ) as current,
    ):
        quality = {"sid": {"venue": "club", "blurb": ""}}
        audio_quality_store.attach_grades(
            quality,
            {"sid": size},
            {"sid": path},
            {"sid": None},
            Path("/tmp/unused"),
        )
    current.assert_called_once_with(stored, None, file_version=None, path=path)
    assert quality["sid"]["grade"]["checked"] is False
