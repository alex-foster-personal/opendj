"""Genre HTTP routes and the Library row's one chosen genre (GENRE-04, GENRE-06, GENRE-07).

- [if] a key is missing [then] /genres/status names it and /genres/infer answers 409 genre_key_missing naming it, [else stop].
- [if] inference ran [then] the row shows the fused genre and a beatport finding replaces it, [else stop].
- [if] the genre lane drains [then] queued tracks are settled done, or skipped with the missing key named, [else stop].
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.analysis import queue_user, queue_user_genre
from apps.analysis.store import open_conn
from apps.genre_infer import findings, pipeline, providers
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.genre_infer.pipeline_support import ProviderServer, library, provider_server

pytestmark = pytest.mark.requirement("GENRE-06")


@pytest.fixture
def live(monkeypatch: pytest.MonkeyPatch) -> Iterator[ProviderServer]:
    with provider_server() as srv:
        monkeypatch.setenv(providers.OPENROUTER_KEY_ENV, "k1")
        monkeypatch.setenv(providers.SERPER_KEY_ENV, "k2")
        monkeypatch.setenv(providers.OPENROUTER_ROOT_ENV, srv.base)
        monkeypatch.setenv(providers.SERPER_URL_ENV, srv.base + "/search")
        monkeypatch.setattr(providers, "MAX_ATTEMPTS", 1)
        yield srv


def _client(state: Path) -> TestClient:
    app = create_app(
        backend=SqliteBackend(state),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state),
        mount_frontend=False,
    )
    return TestClient(app)


def _rows(client: TestClient) -> dict[str, dict]:
    resp = client.get("/api/v1/tracks")
    assert resp.status_code == 200, resp.text
    return {r["stable_id"]: r for r in resp.json()["items"]}


def test_missing_key_is_named_in_status_and_409(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(providers.SERPER_KEY_ENV, raising=False)
    monkeypatch.setenv(providers.OPENROUTER_KEY_ENV, "k1")
    _data, state = library(tmp_path)
    with _client(state) as client:
        status = client.get("/api/v1/genres/status").json()
        assert status["inference"]["available"] is False
        assert status["inference"]["missing_keys"] == [providers.SERPER_KEY_ENV]
        resp = client.post("/api/v1/genres/infer", json={"stable_ids": ["t-fred"]})
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "genre_key_missing"
        assert resp.json()["detail"]["missing_key"] == providers.SERPER_KEY_ENV
        assert client.post("/api/v1/genres/enqueue", json={"all_missing": True}).status_code == 409


def test_library_row_shows_one_chosen_genre_with_its_source(tmp_path: Path, live: ProviderServer) -> None:
    _data, state = library(tmp_path)
    with _client(state) as client:
        before = _rows(client)
        assert before["t-fred"]["genre"] is None and before["t-fred"]["genre_source"] is None
        assert before["t-fred2"]["genre"] == "Electronic" and before["t-fred2"]["genre_source"] == "library-tag"
        out = client.post("/api/v1/genres/infer", json={"stable_ids": ["t-fred", "t-fred2"]})
        assert out.status_code == 200, out.text
        assert out.json()["done"] == 2
        fused = client.get("/api/v1/genres", params={"ids": ["t-fred"]}).json()["tracks"]["t-fred"]
        assert fused["chosen"]["provider"] == "odj-fused"
        rows = _rows(client)
        assert rows["t-fred"]["genre"] == fused["chosen"]["genre"]
        assert rows["t-fred"]["genre_source"] == "odj-fused"
        # GENRE-09: the library's own tag outranks the fused guess by default precedence.
        assert rows["t-fred2"]["genre_source"] == "library-tag", (
            "if inference hides an existing library genre then it overwrote it"
        )
        attach = client.post(
            "/api/v1/genres/findings",
            json={
                "stable_id": "t-fred",
                "provider": "beatport",
                "genre": "Afro House",
                "confidence": 1.0,
                "source": "https://example.test/t",
            },
        )
        assert attach.status_code == 201, attach.text
        row = _rows(client)["t-fred"]
        assert (row["genre"], row["genre_source"]) == ("Afro House", "beatport")
        # Config is the whole policy: drop beatport and the fused guess is back.
        cfg = client.put("/api/v1/genres/config", json={"precedence": ["user", "odj-fused", "library-tag"]})
        assert cfg.status_code == 200, cfg.text
        assert _rows(client)["t-fred"]["genre_source"] == "odj-fused"
        assert client.put("/api/v1/genres/config", json={"precedence": []}).status_code == 422
        sim = client.get("/api/v1/genres/t-fred/similar").json()
        assert [s["stable_id"] for s in sim["similar"]] == ["t-fred2"]
        assert client.get("/api/v1/genres/t-id/similar").status_code == 404
        assert client.delete("/api/v1/genres/findings/t-fred/beatport").json() == {"removed": True}
        assert client.delete("/api/v1/genres/findings/t-fred/beatport").status_code == 404


def test_attach_refuses_reserved_provider_and_unknown_track(tmp_path: Path) -> None:
    _data, state = library(tmp_path)
    body = {"stable_id": "t-fred", "provider": "odj-fused", "genre": "House", "confidence": 1, "source": "me"}
    with _client(state) as client:
        assert client.post("/api/v1/genres/findings", json=body).status_code == 422
        assert (
            client.post(
                "/api/v1/genres/findings", json=body | {"provider": "beatport", "stable_id": "nope"}
            ).status_code
            == 404
        )


def _drain(state: Path, data: Path, *, dry: bool = False) -> str:
    conn = open_conn(state)
    try:
        return queue_user_genre.tick_genre(conn, runner_id="t", data_dir=data, stems_root=data / "stems", dry=dry)
    finally:
        conn.close()


def _items(state: Path) -> dict[str, tuple[str, str | None]]:
    conn = sqlite3.connect(str(state))
    try:
        return {
            r[0]: (r[1], r[2])
            for r in conn.execute("SELECT stable_id, state, reason FROM analysis_queue_item WHERE lane = 'genre'")
        }
    finally:
        conn.close()


def _enqueue(state: Path, data: Path, ids: list[str]) -> None:
    conn = open_conn(state)
    try:
        queue_user.enqueue_next(conn, lane="genre", stable_ids=ids, stems_root=data / "stems", data_dir=data)
    finally:
        conn.close()


def test_genre_lane_settles_done_skipped_and_unavailable(
    tmp_path: Path, live: ProviderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the genre lane drains [then] it settles done, has_chosen_genre and unavailable naming the key, [else stop]."""
    data, state = library(tmp_path)
    _enqueue(state, data, ["t-fred", "t-id"])
    assert _drain(state, data) == "ran"
    items = _items(state)
    assert items["t-fred"][0] == "done"
    assert items["t-id"] == ("skipped", "no_artist_title")
    _enqueue(state, data, ["t-fred"])
    _drain(state, data)
    # #12687: a track that now has a chosen genre is skipped before the up_to_date digest check.
    assert _items(state)["t-fred"] == ("skipped", pipeline.SKIP_HAS_CHOSEN_GENRE)
    monkeypatch.delenv(providers.OPENROUTER_KEY_ENV)
    # t-copy carries no genre, so the chosen-genre skip cannot pre-empt the unavailable leg.
    _enqueue(state, data, ["t-copy"])
    assert _drain(state, data) == "unavailable"
    state_, reason = _items(state)["t-copy"]
    assert state_ == "skipped" and providers.OPENROUTER_KEY_ENV in (reason or "")


def test_dry_runner_never_produces_a_genre(tmp_path: Path, live: ProviderServer) -> None:
    data, state = library(tmp_path)
    _enqueue(state, data, ["t-fred"])
    assert _drain(state, data, dry=True) == "dry"
    assert _items(state)["t-fred"] == ("skipped", queue_user_genre.SKIP_DRY_RUNNER)
    assert sum(live.hits.values()) == 0
    conn = sqlite3.connect(str(state))
    findings.ensure_schema(conn)
    assert findings.findings_for(conn, ["t-fred"]) == {}


@pytest.mark.requirement("GENRE-07")
def test_settings_page_names_missing_genre_keys(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a genre key is missing [then] the Settings page names it, [else stop]."""
    monkeypatch.delenv(providers.OPENROUTER_KEY_ENV, raising=False)
    monkeypatch.setenv(providers.SERPER_KEY_ENV, "k2")
    _data, state = library(tmp_path)
    with _client(state) as client:
        groups = client.get("/api/v1/settings").json()["groups"]
    genre = {i["key"]: i for i in next(g for g in groups if g["group"] == "Genre inference")["items"]}
    assert genre["genre_inference_available"]["value"] is False
    assert providers.OPENROUTER_KEY_ENV in genre["genre_inference_available"]["note"]
    assert genre["genre_precedence"]["value"] == "user > library-tag > beatport > odj-fused"


def test_an_inferred_genre_never_unhides_a_sample(tmp_path: Path) -> None:
    """[if] a sample-genre track gets a finding [then] the Library still hides it, [else stop]."""
    _data, state = library(tmp_path)
    conn = sqlite3.connect(str(state))
    conn.execute(
        "INSERT INTO track_fields (stable_id, field_name, value_json, source, confidence, modified_at) "
        "VALUES ('t-copy', 'genre', '\"Loop Samples\"', 'inferred', 0.7, '2026-10-12T00:00:00Z')"
    )
    conn.commit()
    conn.close()
    with _client(state) as client:
        assert "t-copy" not in _rows(client)
        attach = {"stable_id": "t-copy", "provider": "beatport", "genre": "House", "confidence": 1.0, "source": "x"}
        assert client.post("/api/v1/genres/findings", json=attach).status_code == 201
        assert "t-copy" not in _rows(client), "a finding un-hid a rekordbox sample"


def test_rows_read_findings_from_a_flat_layout_database(tmp_path: Path) -> None:
    """[if] the library database sits flat in its data root [then] rows still show its findings, [else stop]."""
    _data, nested = library(tmp_path / "nested")
    root = tmp_path / "flat"
    root.mkdir()
    state = root / "library.db"
    state.write_bytes(nested.read_bytes())
    with _client(state) as client:
        attach = {
            "stable_id": "t-fred",
            "provider": "beatport",
            "genre": "Afro House",
            "confidence": 1.0,
            "source": "x",
        }
        assert client.post("/api/v1/genres/findings", json=attach).status_code == 201
        row = _rows(client)["t-fred"]
    assert (row["genre"], row["genre_source"]) == ("Afro House", "beatport")


def test_leaving_user_out_of_the_precedence_hides_the_users_edit(tmp_path: Path) -> None:
    """[if] precedence omits user [then] a typed genre is not shown as library-tag, [else stop]."""
    _data, state = library(tmp_path)
    with _client(state) as client:
        etag = client.get("/api/v1/tracks/t-fred").headers["etag"]
        edit = client.patch("/api/v1/tracks/t-fred", json={"genre": "Typed By Me"}, headers={"If-Match": etag})
        assert edit.status_code == 200, edit.text
        assert _rows(client)["t-fred"]["genre_source"] == "user"
        assert client.put("/api/v1/genres/config", json={"precedence": ["library-tag"]}).status_code == 200
        row = _rows(client)["t-fred"]
    assert row["genre"] is None and row["genre_source"] is None


def test_a_precedence_without_the_library_tag_tells_the_frontend_not_to_fill_it(tmp_path: Path) -> None:
    """[if] precedence omits library-tag and nothing in it has a genre [then] the row's reason says so in the frontend's own string, [else stop]."""
    import re

    from apps.webui.server.rb_vendor_pkg import track_rows

    _data, state = library(tmp_path)
    with _client(state) as client:
        assert _rows(client)["t-fred2"]["genre"] == "Electronic"
        assert client.put("/api/v1/genres/config", json={"precedence": ["beatport"]}).status_code == 200
        row = _rows(client)["t-fred2"]
    assert row["genre"] is None and row["genre_reason"] == track_rows.GENRE_REASON_LIBRARY_TAG_HIDDEN
    source = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/rb/genre-source.ts"
    mirrored = re.search(r"GENRE_REASON_LIBRARY_TAG_HIDDEN =\s*'([^']+)'", source.read_text(encoding="utf-8"))
    assert mirrored is not None and mirrored.group(1) == track_rows.GENRE_REASON_LIBRARY_TAG_HIDDEN


def test_genre_changes_publish_a_kind_the_library_listens_to(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a finding is attached [then] the event kind is one the frontend bus accepts, [else stop]."""
    import re

    from apps.webui.server.routes import genres as genre_routes

    bus = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/api/events-bus.ts"
    block = re.search(r"LIBRARY_KINDS = \[(.*?)\] as const", bus.read_text(encoding="utf-8"), re.S)
    assert block is not None, "LIBRARY_KINDS not found in events-bus.ts"
    kinds = set(re.findall(r"'([a-z_]+)'", block.group(1)))
    assert "tracks" in kinds
    seen: list[dict] = []
    monkeypatch.setattr(genre_routes, "publish", lambda _topic, payload: seen.append(payload))
    _data, state = library(tmp_path)
    with _client(state) as client:
        attach = {"stable_id": "t-fred", "provider": "beatport", "genre": "House", "confidence": 1.0, "source": "x"}
        assert client.post("/api/v1/genres/findings", json=attach).status_code == 201
    assert seen and all(p["kind"] in kinds for p in seen), seen


def test_auto_inference_retries_an_old_failure_but_not_a_fresh_one(tmp_path: Path, live: ProviderServer) -> None:
    """[if] auto-infer is on [then] a failure older than the retry window is queued again and a fresh one is not, [else stop]."""
    data, state = library(tmp_path)
    audio = tmp_path / "juno.mp3"
    audio.write_bytes(b"\0" * 1024)
    conn = open_conn(state)
    # Only t-fred has audio on this machine, so the real eligibility path picks it alone.
    conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = 't-fred'", (str(audio),))
    findings.ensure_schema(conn)
    findings.update_config(conn, {"auto_infer": True})
    conn.commit()
    conn.close()
    queue_user_genre._last_empty_scan.clear()
    live.fail.add("/search")
    assert _drain(state, data) == "enqueued"
    assert set(_items(state)) == {"t-fred"}
    assert _drain(state, data) == "ran"
    assert _items(state)["t-fred"][0] == "failed"
    live.fail.clear()
    queue_user_genre._last_empty_scan.clear()
    assert _drain(state, data) == "empty", "a fresh failure was retried at once"
    conn = sqlite3.connect(str(state))
    conn.execute("UPDATE analysis_queue_item SET finished_at = '2026-01-01T00:00:00Z' WHERE lane = 'genre'")
    conn.commit()
    conn.close()
    queue_user_genre._last_empty_scan.clear()
    assert _drain(state, data) == "enqueued"
    assert _drain(state, data) == "ran"
    assert _items(state)["t-fred"][0] == "done"


def test_a_genre_job_cancelled_mid_call_stores_nothing(tmp_path: Path, live: ProviderServer) -> None:
    """[if] a running genre job is cancelled while its calls are in flight [then] no finding is stored, [else stop]."""
    data, state = library(tmp_path)
    _enqueue(state, data, ["t-fred"])

    def cancel_then_answer(reply: dict) -> dict:
        conn = open_conn(state)
        try:
            queue_user.cancel_item(conn, lane="genre", stable_id="t-fred")
        finally:
            conn.close()
        return reply

    live.transform["/alpha/decisions"] = cancel_then_answer
    _drain(state, data)
    assert _items(state)["t-fred"][0] == "cancelled"
    # The search was paid for: it stays cached even though nothing else was stored.
    conn = sqlite3.connect(str(state))
    assert conn.execute("SELECT COUNT(*) FROM genre_search_cache").fetchone()[0] == 1
    conn.close()
    conn = sqlite3.connect(str(state))
    findings.ensure_schema(conn)
    assert findings.findings_for(conn, ["t-fred"]) == {}


def test_a_claim_left_running_by_a_dead_engine_is_picked_up_again(tmp_path: Path, live: ProviderServer) -> None:
    """[if] a genre job was left running by an engine that exited [then] the next engine runs it, [else stop]."""
    data, state = library(tmp_path)
    _enqueue(state, data, ["t-fred"])
    conn = sqlite3.connect(str(state))
    conn.execute("UPDATE analysis_queue_item SET state = 'running', runner_id = 'libjobs-genre-1' WHERE lane = 'genre'")
    conn.commit()
    conn.close()
    queue_user_genre._released.clear()
    assert _drain(state, data) == "ran"
    assert _items(state)["t-fred"][0] == "done"


def test_the_lane_waits_while_another_run_holds_the_database(tmp_path: Path, live: ProviderServer) -> None:
    """[if] another run holds the genre inference lock [then] the lane claims nothing this tick, then runs the next, [else stop]."""
    import threading

    from apps.genre_infer import pipeline

    data, state = library(tmp_path)
    _enqueue(state, data, ["t-fred"])
    conn = open_conn(state)
    lock = pipeline.inference_lock(conn)
    conn.close()
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with lock:
            held.set()
            release.wait(10)

    holder = threading.Thread(target=hold)
    holder.start()
    assert held.wait(10)
    try:
        assert _drain(state, data) == "busy"
        assert _items(state)["t-fred"][0] == "pending"
    finally:
        release.set()
        holder.join(10)
    assert _drain(state, data) == "ran"
    assert _items(state)["t-fred"][0] == "done"


def test_a_placeholder_track_is_queued_once_its_metadata_is_fixed(tmp_path: Path, live: ProviderServer) -> None:
    """[if] a present track's title is a placeholder [then] auto-infer leaves it out until the title is real, then queues it, [else stop]."""
    data, state = library(tmp_path)
    audio = tmp_path / "id.mp3"
    audio.write_bytes(b"\0" * 1024)
    conn = open_conn(state)
    conn.execute("UPDATE tracks SET file_path = ? WHERE stable_id = 't-id'", (str(audio),))
    findings.ensure_schema(conn)
    findings.update_config(conn, {"auto_infer": True})
    conn.commit()
    conn.close()
    queue_user_genre._last_empty_scan.clear()
    assert _drain(state, data) == "empty"
    assert _items(state) == {}
    conn = open_conn(state)
    conn.execute(
        "UPDATE tracks SET title = 'Willow (lift me out of here)', artists_json = '[\"Juno Harte..\"]' WHERE stable_id = 't-id'"
    )
    conn.commit()
    conn.close()
    queue_user_genre._last_empty_scan.clear()
    assert _drain(state, data) == "enqueued"
    assert set(_items(state)) == {"t-id"}


def test_the_lane_waits_while_another_process_runs_inference(tmp_path: Path, live: ProviderServer) -> None:
    """[if] another process (a CLI run) holds the inference lock [then] the lane claims nothing, then runs once released, [else stop]."""
    import subprocess
    import sys

    data, state = library(tmp_path)
    _enqueue(state, data, ["t-fred"])
    holder_code = (
        "import sqlite3, sys\n"
        "from apps.genre_infer import pipeline\n"
        "lock = pipeline.inference_lock(sqlite3.connect(sys.argv[1]))\n"
        "assert lock.acquire(blocking=False)\n"
        "print('held', flush=True)\n"
        "sys.stdin.read()\n"
        "lock.release()\n"
    )
    root = Path(__file__).resolve().parents[2]
    holder = subprocess.Popen(
        [sys.executable, "-c", holder_code, str(state)],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        assert _drain(state, data) == "busy"
        assert _items(state)["t-fred"][0] == "pending"
    finally:
        holder.communicate(timeout=10)
    assert holder.returncode == 0
    assert _drain(state, data) == "ran"
    assert _items(state)["t-fred"][0] == "done"


@pytest.mark.requirement("GENRE-12623")
def test_attention_enqueue_starts_genre_infer_for_track_without_chosen_genre(
    tmp_path: Path, live: ProviderServer
) -> None:
    """[if] a track without chosen genre is loaded on /performance [then] /genres/enqueue queues it, [else stop]."""
    _data, state = library(tmp_path)
    with _client(state) as client:
        assert _rows(client)["t-fred"]["genre"] is None
        out = client.post("/api/v1/genres/enqueue", json={"stable_ids": ["t-fred"]})
        assert out.status_code == 201, out.text
        body = out.json()
        assert body["eligible"] == 1 and body["queued"] >= 1
    assert _items(state)["t-fred"][0] == "pending"


@pytest.mark.requirement("GENRE-12623")
def test_inferred_genre_row_matches_display_and_family_color(tmp_path: Path, live: ProviderServer) -> None:
    """[if] inference finishes for a stable id [then] the row genre and family color match display, [else stop]."""
    from apps.library_wheel.genre_families import simple_genre_family

    _data, state = library(tmp_path)
    with _client(state) as client:
        assert client.post("/api/v1/genres/infer", json={"stable_ids": ["t-fred"]}).status_code == 200
        row = _rows(client)["t-fred"]
        chosen = client.get("/api/v1/genres", params={"ids": ["t-fred"]}).json()["tracks"]["t-fred"]["chosen"]
    assert row["genre"] == chosen["genre"]
    assert row["genre_source"] == chosen["provider"]
    family = simple_genre_family(row["genre"])
    assert family is not None
    assert row["genre_family"] == family[0] and row["genre_family_color"] == family[1]


@pytest.mark.requirement("GENRE-12623")
def test_simple_genre_family_colors_match_genre_color_ts(tmp_path: Path) -> None:
    """[if] the chosen family is one of the 16 families [then] its palette matches genre-color.ts, [else stop]."""
    import re

    from apps.library_wheel.genre_families import SIMPLE_GENRE_FAMILIES, simple_genre_family

    color_ts = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/rb/genre-color.ts"
    colors = [m.group(1) for m in re.finditer(r"color: '(#[0-9a-fA-F]+)'", color_ts.read_text(encoding="utf-8"))]
    assert len(colors) == len(SIMPLE_GENRE_FAMILIES)
    samples = {
        "drum-and-bass": "Drum & Bass",
        "breakbeat-garage": "UK Garage",
        "techno": "Peak Time Techno",
        "tech-house": "Tech House",
        "deep-house": "Deep House",
        "house": "Afro House",
        "trance": "Psytrance",
        "hardstyle": "Hardstyle",
        "dubstep": "Riddim",
        "hip-hop": "UK Drill",
        "disco-funk-soul": "Nu-Disco",
        "ambient-downtempo": "Lo-Fi",
        "electro-edm": "Big Room",
        "reggae": "Dancehall",
        "jazz-latin-world": "Afrobeat",
        "pop-rock-indie": "Indie Rock",
    }
    for family, color in zip(SIMPLE_GENRE_FAMILIES, colors, strict=True):
        assert family.color.lower() == color.lower()
        got = simple_genre_family(samples[family.name])
        assert got is not None and got[1].lower() == color.lower()


@pytest.mark.requirement("GENRE-12623")
def test_tagged_library_genre_does_not_queue_duplicate_infer(tmp_path: Path, live: ProviderServer) -> None:
    """[if] the library tag already matches the chosen genre [then] attention enqueue queues nothing, [else stop]."""
    _data, state = library(tmp_path)
    with _client(state) as client:
        assert _rows(client)["t-fred2"]["genre_source"] == "library-tag"
        out = client.post("/api/v1/genres/enqueue", json={"stable_ids": ["t-fred2"]})
        assert out.status_code == 201, out.text
        assert out.json()["eligible"] == 0 and out.json()["queued"] == 0
    assert "t-fred2" not in _items(state)
