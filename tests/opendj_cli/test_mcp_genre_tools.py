"""MCP genre tools over a real stdio server and a real engine socket (GENRE-06).

- [if] an agent attaches a beatport finding through genres_attach [then] genres_get shows it as the chosen genre, [else stop].
- [if] a key is missing [then] genres_infer is a tool error carrying genre_key_missing, never an empty result, [else stop].
- [if] OPENDJ_MCP_ENABLE_DESTRUCTIVE is not set [then] genres_write_tag refuses before touching the engine, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from apps.genre_infer import providers
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.genre_infer.pipeline_support import library
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, tool_payload, tool_text
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("GENRE-06")


@pytest.fixture
def genre_engine(tmp_path: Path) -> Iterator[Path]:
    _data, state = library(tmp_path)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(backend=SqliteBackend(state), state_db_path=str(state), mount_frontend=False, enable_cors=False)
    _add_test_health_route(app, "test-boot")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    lock = tmp_path / ".engine.lock"
    lock.write_text(
        json.dumps({"pid": 4242, "role": "opendj-engine", "host": "127.0.0.1", "port": port, "boot_id": "test-boot"}),
        encoding="utf-8",
    )
    try:
        yield lock
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_attach_then_get_shows_the_chosen_genre(genre_engine: Path) -> None:
    attached = call_tool(
        genre_engine,
        "genres_attach",
        {
            "stable_id": "t-fred",
            "provider": "beatport",
            "genre": "Afro House",
            "confidence": 1.0,
            "source": "https://example.test/x",
        },
    )
    assert not attached.is_error, attached
    got = tool_payload(call_tool(genre_engine, "genres_get", {"stable_ids": ["t-fred"]}))
    assert got["tracks"]["t-fred"]["chosen"] == {"genre": "Afro House", "provider": "beatport", "confidence": 1.0}
    status = tool_payload(call_tool(genre_engine, "genres_status", {}))
    assert status["findings_by_provider"] == {"beatport": 1}


def test_infer_without_a_key_is_a_tool_error_naming_it(genre_engine: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The engine runs in this process, so its environment is this one.
    monkeypatch.delenv(providers.OPENROUTER_KEY_ENV, raising=False)
    monkeypatch.setenv(providers.SERPER_KEY_ENV, "k2")
    result = call_tool(genre_engine, "genres_infer", {"stable_ids": ["t-fred"]})
    assert result.is_error
    text = tool_text(result)
    assert "genre_key_missing" in text and providers.OPENROUTER_KEY_ENV in text


def test_write_tag_is_gated_like_other_destructive_calls(genre_engine: Path) -> None:
    result = call_tool(
        genre_engine, "genres_write_tag", {"stable_id": "t-fred"}, env={"OPENDJ_MCP_ENABLE_DESTRUCTIVE": ""}
    )
    assert result.is_error and "destructive_blocked" in tool_text(result)
