"""Tonight's tracklist from the play log: route, CLI and overlay fill (NOWP-11490).

[if] plays at 23:50 and 00:40 local share a night [then] they are one list, [else stop].
[if] a play lands at 06:01 [then] it starts the next night's list, [else stop].
[if] a hidden track is played [then] it lists as ID - ID, [else stop].
[if] a played track left the library [then] its row stays with null metadata, [else stop].
[if] the overlay knows two of five previous tracks [then] the feed fills three, [else stop].
Agent parity: the HTTP route and ``opendj now-playing tracklist`` cover the same capability.

Regression one-liners:
  - if a set past midnight splits into two lists then night_start is wrong
  - if the rollover hour is written outside play_log then the boundary has forked
  - if a deleted track's play is dropped then the tracklist lies about the night
  - if the overlay repeats a play then the fill dedupe is broken
"""

from __future__ import annotations

import ast
import json
import re
import socket
import sqlite3
import subprocess
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.opendj_cli import api_cli
from apps.opendj_cli.__main__ import main
from apps.shared.state import db as state_db
from apps.shared.state import play_log
from apps.shared.state.sync_stamp import canonical_from
from apps.webui.server.routes import now_playing as now_playing_route
from apps.webui.server.sqlite_backend import make_backend
from tests.waits import start_uvicorn_in_thread
from tests.webui.test_track_plays import LOCAL, MAPPED, REMOVED, _master, _state

pytestmark = pytest.mark.requirement("NOWP-11490")

REPO = Path(__file__).resolve().parents[2]
LONDON = ZoneInfo("Europe/London")
TZ_Q = "?tz=Europe/London"
ISO = "2026-01-01T00:00:00.000000+00:00"
HIDDEN = "e" * 40
GONE = "f" * 40


def _local(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=LONDON)  # type: ignore[misc]


def _ts(*parts: int) -> str:
    return canonical_from(_local(*parts))


def _seed_metadata(state: Path) -> None:
    conn = state_db.open_rw(state)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, created_at, updated_at) "
            "VALUES (?, 'inferred', 'secret dub', ?, ?)",
            (HIDDEN, ISO, ISO),
        )
        conn.execute("UPDATE tracks SET artists_json = ? WHERE stable_id = ?", (json.dumps(["Artist A"]), MAPPED))
        rows = [
            (MAPPED, "key", "8A", "rekordbox"),
            (MAPPED, "bpm", 124.0, "rekordbox"),
            (HIDDEN, "key", "5A", "rekordbox"),
            (HIDDEN, "bpm", 128.0, "rekordbox"),
            (HIDDEN, "tracklist_hidden", True, "manual"),
        ]
        for sid, name, value, source in rows:
            conn.execute(
                "INSERT INTO track_fields(stable_id, field_name, value_json, source, confidence, modified_at) "
                "VALUES (?, ?, ?, ?, 1.0, ?)",
                (sid, name, json.dumps(value), source, ISO),
            )
        conn.commit()
    finally:
        conn.close()


def _insert_plays(state: Path, plays: list[tuple[str, str]]) -> None:
    conn = sqlite3.connect(str(state))
    try:
        for n, (sid, ts) in enumerate(plays):
            payload = play_log.play_payload(play_id=f"p{n}", audible_s=75.0, deck=1, duration_ms=200_000)
            conn.execute(
                "INSERT INTO events(ts, kind, stable_id, payload_json, actor) VALUES (?, ?, ?, ?, ?)",
                (ts, play_log.PLAY_KIND, sid, json.dumps(payload), "test"),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    master, state = tmp_path / "master.plain.db", tmp_path / "state.db"
    _master(master)
    _state(state)
    _seed_metadata(state)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", master)
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    return SimpleNamespace(master=master, state=state)


def _set_now(monkeypatch: pytest.MonkeyPatch, now: datetime) -> None:
    monkeypatch.setattr(now_playing_route, "_now", lambda: now)


@pytest.fixture
def client(paths: SimpleNamespace) -> Iterator[TestClient]:
    app = FastAPI()
    app.state.backend = make_backend(paths.state)
    app.state.state_db_path = paths.state
    app.include_router(now_playing_route.router, prefix="/api/v1")
    with TestClient(app) as test_client:
        yield test_client


def _rows(client: TestClient) -> list[dict[str, Any]]:
    response = client.get(f"/api/v1/now-playing/tracklist{TZ_Q}")
    assert response.status_code == 200, response.text
    return list(response.json()["rows"])


# ----- night boundary


def test_night_start_unit_cases() -> None:
    """[if] now sits either side of the rollover [then] tonight starts at the right 06:00, [else stop]."""
    assert play_log.night_start(_local(2026, 11, 10, 5, 59), LONDON) == _ts(2026, 11, 9, 6, 0)
    assert play_log.night_start(_local(2026, 11, 10, 6, 0), LONDON) == _ts(2026, 11, 10, 6, 0)
    assert play_log.night_start(_local(2026, 10, 25, 3, 0), LONDON) == _ts(2026, 10, 24, 6, 0)
    assert play_log.night_start(_local(2026, 10, 25, 7, 0), LONDON) == "2026-10-25T06:00:00.000000+00:00"
    with pytest.raises(ValueError):
        play_log.night_start(datetime(2026, 11, 10, 2, 0), LONDON)  # noqa: DTZ001  # naive on purpose


def test_night_spans_midnight_and_breaks_at_0600(
    client: TestClient, paths: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] plays at 23:50 and 00:40 then 06:01 [then] the first two are one night, [else stop]."""
    _insert_plays(
        paths.state,
        [
            (MAPPED, _ts(2026, 11, 9, 23, 50)),
            (LOCAL, _ts(2026, 11, 10, 0, 40)),
            (HIDDEN, _ts(2026, 11, 10, 6, 1)),
        ],
    )
    _set_now(monkeypatch, _local(2026, 11, 10, 2, 0))
    assert [r["stable_id"] for r in _rows(client)] == [MAPPED, LOCAL, HIDDEN]
    _set_now(monkeypatch, _local(2026, 11, 10, 6, 30))
    assert [r["stable_id"] for r in _rows(client)] == [HIDDEN]


#: A bare clock literal used as data ("06:00", "T06:00:00"); prose that names the hour is not one.
_TIME_LITERAL = re.compile(r"T?0?6:00(:00)?")


def _rollover_literals(tree: ast.AST) -> list[int]:
    hits = []
    for node in ast.walk(tree):
        is_clock = (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and bool(_TIME_LITERAL.fullmatch(node.value.strip()))
        )
        is_hour_kw = (
            isinstance(node, ast.keyword)
            and node.arg == "hour"
            and isinstance(node.value, ast.Constant)
            and node.value.value == 6
        )
        is_rollover_const = (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and node.value.value == 6
            and any(isinstance(t, ast.Name) and "ROLLOVER" in t.id for t in node.targets)
        )
        if is_clock or is_hour_kw or is_rollover_const:
            hits.append(node.lineno)  # type: ignore[attr-defined]
    return hits


def test_rollover_hour_lives_in_one_place() -> None:
    """[if] code anywhere in apps/ writes the 06:00 rollover [then] it is play_log's constant, [else stop]."""
    files = subprocess.run(
        ["git", "ls-files", "apps/*.py"], cwd=REPO, check=True, capture_output=True, text=True
    ).stdout.split()
    found: dict[str, list[int]] = {}
    for rel in files:
        tree = ast.parse((REPO / rel).read_text(encoding="utf-8"))
        hits = _rollover_literals(tree)
        if hits:
            found[rel] = hits
    assert list(found) == ["apps/shared/state/play_log.py"], found
    assert len(found["apps/shared/state/play_log.py"]) == 1


# ----- rows


def test_rows_in_played_at_order_with_metadata(
    client: TestClient, paths: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] plays are inserted out of order [then] rows follow played_at with joined metadata, [else stop]."""
    _insert_plays(
        paths.state,
        [
            (LOCAL, _ts(2026, 11, 10, 1, 0)),
            (MAPPED, _ts(2026, 11, 9, 22, 0)),
        ],
    )
    _set_now(monkeypatch, _local(2026, 11, 10, 2, 0))
    rows = _rows(client)
    assert [r["stable_id"] for r in rows] == [MAPPED, LOCAL]
    first = rows[0]
    assert (first["artist"], first["title"], first["key"], first["bpm"]) == ("Artist A", "track a", "8A", 124.0)
    assert first["played_at"] == _ts(2026, 11, 9, 22, 0)
    assert first["in_library"] is True


def test_hidden_track_renders_id_dash_id(
    client: TestClient, paths: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a track is tracklist_hidden [then] it reads ID - ID with key and BPM kept, [else stop]."""
    _insert_plays(paths.state, [(HIDDEN, _ts(2026, 11, 9, 23, 0))])
    _set_now(monkeypatch, _local(2026, 11, 10, 2, 0))
    (row,) = _rows(client)
    assert (row["artist"], row["title"], row["hidden"]) == ("ID", "ID", True)
    assert (row["key"], row["bpm"]) == ("5A", 128.0)


def test_deleted_track_kept_with_null_metadata(
    client: TestClient, paths: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a played track was deleted or tombstoned [then] its row stays with null metadata, [else stop]."""
    _insert_plays(paths.state, [(GONE, _ts(2026, 11, 9, 23, 0)), (REMOVED, _ts(2026, 11, 9, 23, 30))])
    _set_now(monkeypatch, _local(2026, 11, 10, 2, 0))
    rows = _rows(client)
    assert [r["stable_id"] for r in rows] == [GONE, REMOVED]
    for row in rows:
        assert (row["artist"], row["title"], row["key"], row["bpm"], row["in_library"]) == (
            None,
            None,
            None,
            None,
            False,
        )


def test_bad_tz_is_422(client: TestClient) -> None:
    """[if] tz is not an IANA zone [then] the route answers 422 BAD_TZ, [else stop]."""
    response = client.get("/api/v1/now-playing/tracklist?tz=Mars/Base")
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "BAD_TZ"


# ----- CLI


@pytest.fixture
def engine(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    base_url = f"http://127.0.0.1:{int(listener.getsockname()[1])}"
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(client.app, log_level="warning"), what="the engine", sockets=[listener]
    )
    monkeypatch.setattr(
        api_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield base_url
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_cli_txt_and_json(
    engine: str,
    client: TestClient,
    paths: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """[if] an agent runs now-playing tracklist [then] txt lines and the route JSON print, [else stop]."""
    _insert_plays(
        paths.state,
        [
            (MAPPED, _ts(2026, 11, 9, 23, 50)),
            (HIDDEN, _ts(2026, 11, 10, 0, 40)),
            (GONE, _ts(2026, 11, 10, 1, 5)),
        ],
    )
    _set_now(monkeypatch, _local(2026, 11, 10, 2, 0))
    capsys.readouterr()
    assert main(["now-playing", "tracklist", "--tz", "Europe/London"]) == api_cli.EXIT_OK
    assert capsys.readouterr().out.splitlines() == [
        "23:50  Artist A - track a",
        "00:40  ID - ID",
        f"01:05  Unknown - Unknown ({GONE})",
    ]
    assert main(["now-playing", "tracklist", "--format", "json", "--tz", "Europe/London"]) == api_cli.EXIT_OK
    assert json.loads(capsys.readouterr().out) == client.get(f"/api/v1/now-playing/tracklist{TZ_Q}").json()
    assert main(["now-playing", "tracklist", "--format", "xml"]) == 1
    assert "usage: opendj now-playing tracklist" in capsys.readouterr().err


# ----- overlay fill


def _fill(previous: list[dict[str, Any]], feed: list[dict[str, Any]], n: int, current: dict[str, Any] | None) -> Any:
    src = (REPO / "apps/now_playing/overlay/tracklist-fill.js").read_text(encoding="utf-8")
    harness = (
        "\nconst a = JSON.parse(process.argv[1]);"
        "\nprocess.stdout.write(JSON.stringify(OpenDjTracklistFill.fillPrevious(a[0], a[1], a[2], a[3])));"
    )
    payload = json.dumps([previous, feed, n, current])
    done = subprocess.run(
        ["node", "-e", src + harness, payload], check=True, capture_output=True, text=True, timeout=30
    )
    return json.loads(done.stdout)


def _entry(sid: str, hour: int) -> dict[str, Any]:
    return {"stable_id": sid, "played_at": f"2026-11-10T0{hour}:00:00.000000+00:00"}


def test_overlay_fill_two_from_resolver_three_from_feed() -> None:
    """[if] list=5 and previous holds two [then] three older feed rows follow, no repeats, [else stop]."""
    feed = [_entry(f"s{h}", h) for h in range(1, 8)]  # s7 is the playing track
    current, previous = feed[6], [feed[5], feed[4]]
    out = _fill(previous, feed, 5, current)
    assert [e["stable_id"] for e in out] == ["s6", "s5", "s4", "s3", "s2"]
    assert len({(e["stable_id"], e["played_at"]) for e in out}) == 5
    assert _fill(previous, feed, 0, current) == []
    assert [e["stable_id"] for e in _fill([], feed, 3, current)] == ["s6", "s5", "s4"]
