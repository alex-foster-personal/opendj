"""OJ deck transport tools against the real loopback engine.

[if] OJ approves a deck operation [then] exactly its catalog order reaches the
page, [else stop].
[if] the page reports a failed step [then] OJ reports command_failed, [else stop].
[if] OJ names deck 0 or 5 [then] it reports invalid_arguments before sending,
[else stop].
[if] no performance page is open [then] OJ reports no_performance_page, [else stop].
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Event, Thread

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.oj_tools.decks import TOOLS
from tests.engine_core.test_assistant_agent import Page, _engine_app, serving


def _run(tool_name: str, base_url: str, args: dict[str, object]) -> object:
    spec = {tool.name: tool for tool in TOOLS}[tool_name]

    async def call() -> object:
        return await spec.run(ToolContext(base_url=base_url, audible=False), args)

    return asyncio.run(call())


@dataclass
class _FailingPage:
    base: str
    orders: list[dict[str, object]] = field(default_factory=list)
    _stop: Event = field(default_factory=Event)

    def _claim_loop(self) -> None:
        with httpx.Client(base_url=self.base, timeout=10.0) as client:
            while not self._stop.is_set():
                claimed = client.get("/api/v1/commands/next", params={"wait_ms": 200}).json()
                if claimed is None:
                    continue
                self.orders.append(claimed)
                client.post(
                    f"/api/v1/commands/{claimed['id']}/result",
                    json={
                        "steps": [{"status": "failed", "error": "deck refused"}],
                        "mirror_delta": {"changed": {}},
                    },
                ).raise_for_status()

    @contextmanager
    def open(self) -> Iterator[_FailingPage]:
        assert httpx.put(f"{self.base}/api/v1/state/ui-mirror", json={"client_open": True}).status_code == 202
        thread = Thread(target=self._claim_loop, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self._stop.set()
            thread.join(timeout=5.0)


def test_deck_load_posts_one_catalog_order_to_the_page(tmp_path) -> None:
    with serving(_engine_app(tmp_path), "the deck OJ engine") as engine, Page(engine).open() as page:
        result = _run("deck_load", engine, {"deck": 2, "stable_id": "agent-001"})

    assert result["order"] == {"single": {"type": "load", "deck": 2, "stable_id": "agent-001"}}
    assert [order["payload"] for order in page.orders] == [result["order"]["single"]]


def test_a_failed_page_step_becomes_command_failed(tmp_path) -> None:
    with (
        serving(_engine_app(tmp_path), "the deck OJ engine") as engine,
        _FailingPage(engine).open(),
        pytest.raises(ToolFailure) as caught,
    ):
        _run("deck_play", engine, {"deck": 2})

    assert caught.value.code == "command_failed"


@pytest.mark.parametrize("deck", [0, 5])
def test_invalid_deck_fails_before_any_order(tmp_path, deck: int) -> None:
    with serving(_engine_app(tmp_path), "the deck OJ engine") as engine, pytest.raises(ToolFailure) as caught:
        _run("deck_unload", engine, {"deck": deck})

    assert caught.value.code == "invalid_arguments"


def test_no_page_fails_no_performance_page(tmp_path) -> None:
    with serving(_engine_app(tmp_path), "the deck OJ engine") as engine, pytest.raises(ToolFailure) as caught:
        _run("deck_pause", engine, {"deck": 2})

    assert caught.value.code == "no_performance_page"
    assert caught.value.message == "Open Gig to control the decks, then ask again."


def test_all_deck_tools_require_confirmation() -> None:
    assert {tool.name: tool.gate for tool in TOOLS} == {
        "deck_load": "confirm",
        "deck_play": "confirm",
        "deck_pause": "confirm",
        "deck_unload": "confirm",
    }
