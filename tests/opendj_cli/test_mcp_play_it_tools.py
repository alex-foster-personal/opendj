"""PLAY IT MCP adapter contracts over synthesized HTTP dependency responses.

[if] agents order or score a playlist [then] HTTP contracts are preserved, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.opendj_cli import mcp_play_it_tools
from apps.opendj_cli.mcp_sdk import CallToolResult, MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error, create_server

pytestmark = pytest.mark.requirement("PLAY-02")

PLAYLIST = "p /?#"
DETAIL_PATH = "/api/v1/playlists/p%20%2F%3F%23"
SOLVE_PATH = "/api/v1/play-it/p%20%2F%3F%23/solve"
SCORE_PATH = "/api/v1/play-it/p%20%2F%3F%23/score"
SAVE_PATH = DETAIL_PATH + "/items:save-order"
# Synthesized route payloads: track IDs deliberately differ from membership IDs.
SOLVE = {
    "playlist_id": PLAYLIST,
    "etag": '"solve-version"',
    "previous_order": ["a", "b"],
    "proposed_order": ["b", "a"],
    "unchanged": False,
    "steps": [],
    "constraints_unmet": [],
    "solve_ms": 2.5,
    "unscored_edges": 0,
    "extra": {"preserve": True},
}
DETAIL: dict[str, Any] = {
    "items": ["a", "b"],
    "tracks": [{"stable_id": "a", "item_id": "item-a"}, {"stable_id": "b", "item_id": "item-b"}],
}
SCORE = {"playlist_id": PLAYLIST, "order": ["a", "b"], "objective": 0.75, "extra": ["keep"]}


@dataclass
class MockHTTP:
    server: MCPServer
    replies: list[httpx.Response] = field(default_factory=list)
    calls: list[httpx.Request] = field(default_factory=list)

    def respond(self, body: Any, status: int = 200, **kwargs: Any) -> None:
        self.replies.append(httpx.Response(status, json=body, **kwargs))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert self.replies, f"Unexpected request: {request.method} {request.url}"
        return self.replies.pop(0)


def _server(lock: Path) -> MCPServer:
    server = MCPServer("play-it-test")
    mcp_play_it_tools.register_play_it_tools(
        server, lock_path=lambda: lock, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    return server


@pytest.fixture
def mock_http(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MockHTTP]:
    lock = tmp_path / "engine.lock"
    lock.write_text(json.dumps({"host": "127.0.0.1", "port": 12345}), encoding="utf-8")
    harness = MockHTTP(_server(lock))
    client_factory = httpx.Client

    def client(**kwargs: Any) -> httpx.Client:
        assert kwargs["timeout"] == 30.0
        return client_factory(**kwargs, transport=httpx.MockTransport(harness.handle))

    monkeypatch.setattr(mcp_play_it_tools.httpx, "Client", client)
    yield harness
    assert not harness.replies, "The tool failed to consume its expected HTTP requests"


def _call(server: MCPServer, tool: str = "order_playlist", **arguments: Any) -> Any:
    result = asyncio.run(server.call_tool(tool, {"playlist_id": PLAYLIST, **arguments}))
    assert isinstance(result, CallToolResult)
    return result.structured_content


def _refusal(server: MCPServer, tool: str = "order_playlist", **arguments: Any) -> dict[str, Any]:
    with pytest.raises(ToolError) as refused:
        _call(server, tool, **arguments)
    return json.loads(str(refused.value).removeprefix(f"Error executing tool {tool}: "))


def _requests(harness: MockHTTP) -> list[tuple[str, str, Any]]:
    return [
        (request.method, request.url.raw_path.decode(), json.loads(request.content) if request.content else None)
        for request in harness.calls
    ]


def test_complete_server_registers_tools_once_with_annotations_and_default() -> None:
    """[if] the server is built [then] both tools expose their safety contracts, [else stop]."""
    tools = asyncio.run(create_server().list_tools())
    for name, read_only in [("order_playlist", False), ("score_order", True)]:
        matches = [tool for tool in tools if tool.name == name]
        assert len(matches) == 1
        tool = matches[0]
        assert tool.annotations.read_only_hint is read_only
        if name == "order_playlist":
            assert tool.annotations.destructive_hint is False
            assert tool.input_schema["properties"]["dry_run"]["default"] is True
            assert "dry_run" not in tool.input_schema["required"]


@pytest.mark.parametrize("arguments", [{}, {"dry_run": True}])
def test_preview_returns_full_solve_without_reads_or_writes(mock_http: MockHTTP, arguments: dict) -> None:
    """[if] preview is requested or defaulted [then] only solve is called, [else stop]."""
    mock_http.respond(SOLVE)
    assert _call(mock_http.server, **arguments) == SOLVE
    assert _requests(mock_http) == [("POST", SOLVE_PATH, {})]


@pytest.mark.parametrize("unchanged", [False, True])
def test_apply_maps_memberships_and_keeps_solve_etag(mock_http: MockHTTP, unchanged: bool) -> None:
    """[if] apply is requested [then] one save uses membership IDs and solve etag, [else stop]."""
    solve = {**SOLVE, "unchanged": unchanged}
    mock_http.respond(solve)
    mock_http.respond(DETAIL, headers={"ETag": '"newer-detail-version"'})
    mock_http.respond({"playlist_id": PLAYLIST})
    assert _call(mock_http.server, dry_run=False) == solve
    assert _requests(mock_http) == [
        ("POST", SOLVE_PATH, {}),
        ("GET", DETAIL_PATH, None),
        ("POST", SAVE_PATH, {"item_ids": ["item-b", "item-a"]}),
    ]
    assert mock_http.calls[-1].headers["If-Match"] == SOLVE["etag"]


def test_duplicate_tracks_consume_distinct_memberships_in_order(mock_http: MockHTTP) -> None:
    """[if] tracks repeat [then] each membership is consumed once in occurrence order, [else stop]."""
    mock_http.respond({**SOLVE, "proposed_order": ["a", "b", "a"]})
    mock_http.respond({"tracks": [*DETAIL["tracks"], {"stable_id": "a", "item_id": "item-a2"}]})
    mock_http.respond({})
    _call(mock_http.server, dry_run=False)
    assert _requests(mock_http)[-1] == ("POST", SAVE_PATH, {"item_ids": ["item-a", "item-b", "item-a2"]})


def test_score_posts_order_and_returns_answer_unchanged(mock_http: MockHTTP) -> None:
    """[if] an order is scored [then] only score runs and its complete answer returns, [else stop]."""
    mock_http.respond(SCORE)
    assert _call(mock_http.server, "score_order", order=["a", "b"]) == SCORE
    assert _requests(mock_http) == [("POST", SCORE_PATH, {"order": ["a", "b"]})]


@pytest.mark.parametrize("stage", ["solve", "detail", "save", "score"])
@pytest.mark.parametrize("status", [412, 422])
@pytest.mark.parametrize(
    "body",
    [
        {"error": "order_mismatch", "message": "route refused this order", "details": {"missing": ["b"]}},
        {"detail": "route refused this order"},
        {"type": "about:blank", "title": "Invalid order", "detail": "route refused this order"},
    ],
)
def test_route_refusals_preserve_status_reason_and_stop(
    mock_http: MockHTTP, stage: str, status: int, body: dict[str, Any]
) -> None:
    """[if] any route refuses [then] its status and reason raise without later calls, [else stop]."""
    if stage in {"detail", "save"}:
        mock_http.respond(SOLVE)
    if stage == "save":
        mock_http.respond(DETAIL)
    mock_http.respond(body, status)
    tool = "score_order" if stage == "score" else "order_playlist"
    arguments = {"order": ["a", "b"]} if stage == "score" else {"dry_run": False}
    document = _refusal(mock_http.server, tool, **arguments)
    assert document["status_code"] == status
    assert document["message"] == "route refused this order"
    assert document["detail"] == body
    assert len(mock_http.calls) == {"solve": 1, "detail": 2, "save": 3, "score": 1}[stage]


def test_non_json_refusal_keeps_route_text(mock_http: MockHTTP) -> None:
    """[if] a route refuses in plain text [then] the reason remains a tool error, [else stop]."""
    mock_http.replies.append(httpx.Response(422, text="route refused this order"))
    document = _refusal(mock_http.server, "score_order", order=["a", "b"])
    assert document["status_code"] == 422
    assert document["message"] == document["detail"] == "route refused this order"


@pytest.mark.parametrize(
    "detail",
    [
        {},
        {"tracks": None},
        {"tracks": []},
        {"tracks": [None]},
        {"tracks": [{"stable_id": "a"}, {"stable_id": "b", "item_id": "item-b"}]},
        {"tracks": [{"stable_id": "a", "item_id": ""}, {"stable_id": "b", "item_id": "item-b"}]},
        {"tracks": [{"stable_id": "a", "item_id": "same"}, {"stable_id": "b", "item_id": "same"}]},
        {"tracks": [{"stable_id": "a", "item_id": "1"}, {"stable_id": "c", "item_id": "2"}]},
        {"tracks": [{"stable_id": "a", "item_id": "1"}, {"stable_id": "a", "item_id": "2"}]},
        {"tracks": [*DETAIL["tracks"], {"stable_id": "a", "item_id": "3"}]},
    ],
)
def test_invalid_membership_mapping_fails_before_write(mock_http: MockHTTP, detail: Any) -> None:
    """[if] memberships cannot map exactly [then] apply raises before writing, [else stop]."""
    mock_http.respond(SOLVE)
    mock_http.respond(detail)
    document = _refusal(mock_http.server, dry_run=False)
    assert document["error"] == "invalid_play_it_response"
    assert document["message"]
    assert [request.method for request in mock_http.calls] == ["POST", "GET"]


@pytest.mark.parametrize(
    "patch",
    [
        {"etag": None},
        {"etag": ""},
        {"etag": 1},
        {"proposed_order": None},
        {"proposed_order": "ab"},
        {"proposed_order": ["a", 1]},
    ],
)
def test_invalid_solve_apply_fields_fail_before_detail(mock_http: MockHTTP, patch: dict) -> None:
    """[if] solve lacks valid apply fields [then] no detail or write is attempted, [else stop]."""
    mock_http.respond({**SOLVE, **patch})
    assert _refusal(mock_http.server, dry_run=False)["error"] == "invalid_play_it_response"
    assert len(mock_http.calls) == 1


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("order_playlist", {}),
        ("score_order", {"order": ["a", "b"]}),
    ],
)
def test_missing_lock_uses_shared_engine_error(tmp_path: Path, tool: str, arguments: dict) -> None:
    """[if] the engine lock is missing [then] the shared not-running error raises, [else stop]."""
    lock = tmp_path / "missing.lock"
    document = _refusal(_server(lock), tool, **arguments)
    assert document["error"] == "engine_not_running"
    assert document["lock_path"] == str(lock)


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("order_playlist", {}),
        ("score_order", {"order": ["a", "b"]}),
    ],
)
def test_transport_failure_uses_shared_unreachable_error(
    mock_http: MockHTTP, monkeypatch: pytest.MonkeyPatch, tool: str, arguments: dict
) -> None:
    """[if] HTTP transport fails [then] the shared unreachable error raises, [else stop]."""

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    monkeypatch.setattr(mock_http, "handle", fail)
    document = _refusal(mock_http.server, tool, **arguments)
    assert document["error"] == "engine_unreachable"
    assert "connection refused" in document["message"]
