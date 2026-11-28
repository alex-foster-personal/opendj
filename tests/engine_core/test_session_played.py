"""Session played set survives crashes and relaunches (SESSION-PLAYED-01).

[if] tracks are marked played and the engine is rebuilt over the same data dir [then] the set comes back, [else stop].
[if] the app relaunches 3 h after the last play [then] the set is live, not expired, [else stop].
[if] the app relaunches 13 h after the last play [then] the set is still there, flagged expired with its start time, [else stop].
[if] an expired session is resumed [then] it is live again with every id, [else stop].
[if] a new session is started [then] the played set is empty and the old one is archived on disk, [else stop].
[if] the process dies mid-write [then] the previous file still parses with every id, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.engine_core.app import create_app
from apps.engine_core.config import EngineConfig, apply_env_contract, prepare_layout
from apps.engine_core.session_played import (
    NEW_PATH,
    PLAYED_PATH,
    RESUME_PATH,
    SESSION_IDLE_EXPIRY_MS,
    SessionPlayedStore,
)

pytestmark = pytest.mark.requirement("SESSION-PLAYED-01")

HOUR_MS = 3_600_000


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "data"
    (root / "state").mkdir(parents=True)
    monkeypatch.setenv("MDT_DATA_DIR", str(root))
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    cfg = EngineConfig(data_dir=root, host="127.0.0.1", port=8787)
    apply_env_contract(cfg)
    prepare_layout(cfg)
    return root


def _client(data_dir: Path) -> TestClient:
    return TestClient(
        create_app(EngineConfig(data_dir=data_dir, host="127.0.0.1", port=8787)), base_url="http://127.0.0.1"
    )


def _now_ms() -> int:
    return int(time.time() * 1000)


def test_played_set_survives_engine_rebuild(data_dir: Path) -> None:
    with _client(data_dir) as first:
        for stable_id in ("a1", "b2", "a1"):
            assert first.post(PLAYED_PATH, json={"stable_id": stable_id}).status_code == 200
    with _client(data_dir) as relaunched:
        body = relaunched.get(PLAYED_PATH).json()
    assert body["played_ids"] == ["a1", "b2"], "if the played set does not survive a relaunch then broken"
    assert body["expired"] is False


def test_relaunch_after_three_hours_keeps_session_live(data_dir: Path) -> None:
    store = SessionPlayedStore(data_dir)
    store.add("t1", now_ms=_now_ms() - 3 * HOUR_MS)
    with _client(data_dir) as client:
        body = client.get(PLAYED_PATH).json()
    assert body["played_ids"] == ["t1"], "if a 3 h gap drops the played set then broken"
    assert body["expired"] is False
    assert body["idle_ms"] >= 3 * HOUR_MS - 5_000


def test_relaunch_after_thirteen_hours_flags_expired_but_keeps_ids(data_dir: Path) -> None:
    store = SessionPlayedStore(data_dir)
    stamp = _now_ms() - 13 * HOUR_MS
    store.add("t1", now_ms=stamp)
    with _client(data_dir) as client:
        body = client.get(PLAYED_PATH).json()
        assert body["expired"] is True, "if a 13 h old session reads live then broken"
        assert body["played_ids"] == ["t1"], "if expiry silently drops the played set then broken"
        assert body["last_activity_ms"] == stamp
        assert body["expiry_ms"] == SESSION_IDLE_EXPIRY_MS
        resumed = client.post(RESUME_PATH).json()
    assert resumed["expired"] is False
    assert resumed["played_ids"] == ["t1"], "if resume loses ids then broken"


def test_new_session_clears_and_archives(data_dir: Path) -> None:
    with _client(data_dir) as client:
        client.post(PLAYED_PATH, json={"stable_id": "old"})
        before = client.get(PLAYED_PATH).json()
        fresh = client.post(NEW_PATH).json()
        assert fresh["played_ids"] == [], "if New session keeps old played tracks then broken"
        assert fresh["session_id"] != before["session_id"]
        assert client.get(PLAYED_PATH).json()["played_ids"] == []
    archived = list((data_dir / "state" / "session" / "archive").glob("played-*.json"))
    assert len(archived) == 1, "if New session deletes the old session instead of archiving then broken"
    assert [row["stable_id"] for row in json.loads(archived[0].read_text())["played"]] == ["old"]


def test_resume_without_a_session_is_404(data_dir: Path) -> None:
    with _client(data_dir) as client:
        assert client.post(RESUME_PATH).status_code == 404


def test_blank_stable_id_is_422(data_dir: Path) -> None:
    with _client(data_dir) as client:
        assert client.post(PLAYED_PATH, json={"stable_id": "  "}).status_code == 422


def test_crash_mid_write_keeps_previous_file(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionPlayedStore(data_dir)
    store.add("keep-1", now_ms=_now_ms())
    store.add("keep-2", now_ms=_now_ms())

    def _die(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt("simulated kill between temp write and rename")

    monkeypatch.setattr(os, "replace", _die)
    with pytest.raises(KeyboardInterrupt):
        store.add("lost", now_ms=_now_ms())
    monkeypatch.undo()
    # A temp left by a harder kill (no cleanup ran) must not confuse the reader.
    (store.path.parent / f".{store.path.name}.abc.tmp").write_text('{"half', encoding="utf-8")
    status = SessionPlayedStore(data_dir).status(now_ms=_now_ms())
    assert status["played_ids"] == ["keep-1", "keep-2"], "if a crash mid-write corrupts the played set then broken"


def test_corrupt_file_fails_loud(data_dir: Path) -> None:
    store = SessionPlayedStore(data_dir)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{not json", encoding="utf-8")
    with _client(data_dir) as client:
        response = client.get(PLAYED_PATH)
    assert response.status_code == 500
    assert "session played file" in response.json()["detail"]


def test_cli_and_mcp_reach_the_same_document(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the CLI or MCP session verbs are missing or disagree with HTTP [then] broken (agent parity)."""
    from apps.opendj_cli import session_cli
    from apps.opendj_cli.mcp_server import create_server

    with _client(data_dir) as client:
        client.post(PLAYED_PATH, json={"stable_id": "p1"})

        def _request(method: str, url: str) -> object:
            return client.request(method, url.replace("http://engine", ""))

        class _Shim:
            def __init__(self, **_kwargs: object) -> None: ...
            def __enter__(self) -> _Shim:
                return self

            def __exit__(self, *_exc: object) -> None: ...

            request = staticmethod(_request)

        monkeypatch.setattr(session_cli.httpx, "Client", _Shim)
        doc = session_cli.request_session("http://engine", "played")
        assert doc["played_ids"] == ["p1"]
        assert "1 played, live" in session_cli.text_summary(doc)
        assert session_cli.request_session("http://engine", "new")["played_ids"] == []
    tools = {tool.name for tool in asyncio.run(create_server().list_tools())}
    assert {"session_played", "session_resume", "session_new"} <= tools, "if MCP lacks the session tools then broken"
