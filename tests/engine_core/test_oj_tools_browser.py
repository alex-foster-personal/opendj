"""OJ's browser and preview tools against a real engine on loopback (oj_tool_rig) and a page that claims orders over HTTP.

[if] a browser tool sends a different order than the CLI or acts unapproved [then] OJ shows or plays the wrong thing, [else stop].
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.opendj_cli.catalog import VERBS
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: Each browser tool and the bus verb it must name and send.
BROWSER_VERBS: dict[str, str] = {
    "browser_related": "browser_related",
    "browser_related_criteria": "browser_related_criteria",
    "browser_show_playlist": "browser_select_playlist",
    "preview_play": "preview_cue",
    "preview_stop": "preview_stop",
}


@dataclass
class Page:
    """The performance page: publishes an open mirror, claims each order and answers it with ``step``."""

    base: str
    step: dict[str, Any] = field(default_factory=lambda: {"status": "succeeded"})
    orders: list[dict[str, Any]] = field(default_factory=list)
    _stop: threading.Event = field(default_factory=threading.Event)

    def _claim_loop(self) -> None:
        with httpx.Client(base_url=self.base, timeout=10.0) as client:
            while not self._stop.is_set():
                claimed = client.get("/api/v1/commands/next", params={"wait_ms": 200}).json()
                if claimed is None:
                    continue
                self.orders.append(claimed)
                client.post(
                    f"/api/v1/commands/{claimed['id']}/result",
                    json={"steps": [self.step], "mirror_delta": {"changed": {}}},
                )

    @contextmanager
    def open(self) -> Iterator[Page]:
        mirror = {"client_open": True, "decks": {"1": {"playing": False}}}
        assert httpx.put(f"{self.base}/api/v1/state/ui-mirror", json=mirror).status_code == 202
        thread = threading.Thread(target=self._claim_loop, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self._stop.set()
            thread.join(timeout=5.0)


def cli_order(*tokens: str) -> dict[str, Any]:
    """The single order ``opendj <tokens>`` builds, as the CLI's own parser makes it."""
    return single(parse_invocation(list(tokens)))


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with oj_rig(tmp_path) as running:
        yield running


def test_every_browser_tool_is_confirm_gated_and_names_its_verb(rig: OjRig) -> None:
    """[if] a browser tool is missing, not confirm-gated or hides its opendj verb [then] OJ acts unapproved, [else stop]."""
    tools = {name: rig.tool(name) for name in BROWSER_VERBS}
    assert {name: tool.gate for name, tool in tools.items()} == dict.fromkeys(BROWSER_VERBS, "confirm")
    for name, verb in BROWSER_VERBS.items():
        assert f"CLI: opendj {verb}" in tools[name].description, name
    assert "CLI: opendj preview_stop; MCP: command." in tools["preview_stop"].description


@pytest.mark.parametrize(("name", "verb"), list(BROWSER_VERBS.items()))
def test_each_tool_takes_exactly_its_verbs_catalog_arguments(rig: OjRig, name: str, verb: str) -> None:
    """[if] a browser tool's schema adds, drops or loosens a catalog argument of its verb [then] OJ and the CLI differ, [else stop]."""
    parameters = rig.tool(name).parameters
    args = VERBS[verb].args
    assert list(parameters["properties"]) == [argument.key for argument in args]
    assert parameters["required"] == [argument.key for argument in args if not argument.optional]


def test_browser_show_playlist_posts_what_opendj_browser_select_playlist_builds(rig: OjRig) -> None:
    """[if] browser_show_playlist gets a playlist id [then] the page gets the order the CLI builds for browser_select_playlist, [else stop]."""
    expected = cli_order("browser_select_playlist", "pl-42")
    with Page(rig.base_url).open() as page:
        result = rig.run_tool("browser_show_playlist", {"playlist_id": "pl-42"})
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [expected]
    assert result == {"order": expected, "steps": [{"status": "succeeded"}]}


@pytest.mark.parametrize(
    ("name", "args", "tokens"),
    [
        (
            "browser_show_playlist",
            {"playlist_id": "pl-42", "stable_id": "oj-002"},
            ("browser_select_playlist", "pl-42", "oj-002"),
        ),
        ("browser_related", {"active": True}, ("browser_related", "true")),
        ("browser_related", {"active": False}, ("browser_related", "false")),
        (
            "browser_related_criteria",
            {"artist": True, "bpm_percent": 4, "key": False},
            ("browser_related_criteria", "artist=true", "bpm_percent=4", "key=false"),
        ),
        ("preview_play", {"stable_id": "oj-001", "ratio": 0.5}, ("preview_cue", "oj-001", "0.5")),
        ("preview_play", {"stable_id": "oj-001", "ratio": 0, "bpm": 124}, ("preview_cue", "oj-001", "0", "124")),
        ("preview_stop", {}, ("preview_stop",)),
    ],
)
def test_each_browser_tool_posts_the_cli_verb_order(
    rig: OjRig, name: str, args: dict[str, Any], tokens: tuple[str, ...]
) -> None:
    """[if] a browser tool runs with valid arguments [then] the page gets the order the matching opendj command builds, [else stop]."""
    with Page(rig.base_url).open() as page:
        rig.run_tool(name, args)
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [cli_order(*tokens)]


@pytest.mark.parametrize("args", [{"ratio": 0.5}, {"stable_id": "", "ratio": 0.5}, {"stable_id": 7, "ratio": 0.5}])
def test_preview_play_without_a_stable_id_fails_before_any_request(rig: OjRig, args: dict[str, Any]) -> None:
    """[if] preview_play gets no usable stable id [then] it fails invalid_arguments with no page open and no order sent, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("preview_play", args)
    assert caught.value.code == "invalid_arguments"
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure):
        rig.run_tool("preview_play", args)
    assert page.orders == []


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("browser_show_playlist", {}),
        ("browser_related", {"active": "true"}),
        ("browser_related_criteria", {"bpm_percent": 30}),
        ("browser_related_criteria", {"bpm_percent": True}),
        ("browser_related_criteria", {"genre": 1}),
        ("preview_play", {"stable_id": "oj-001"}),
        ("preview_play", {"stable_id": "oj-001", "ratio": 1.5}),
        ("preview_play", {"stable_id": "oj-001", "ratio": 0.5, "bpm": 0}),
    ],
)
def test_a_bad_argument_fails_invalid_arguments_and_sends_nothing(rig: OjRig, name: str, args: dict[str, Any]) -> None:
    """[if] a browser tool gets a missing, mistyped or out-of-range argument [then] it fails invalid_arguments, no order, [else stop]."""
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"
    assert page.orders == []


def test_a_step_the_page_reports_failed_fails_command_failed(rig: OjRig) -> None:
    """[if] the page answers a preview order with a failed step [then] preview_play fails command_failed with its error, [else stop]."""
    failed = {"status": "failed", "error": "preview_cue: oj-404 is not in the library"}
    with Page(rig.base_url, step=failed).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("preview_play", {"stable_id": "oj-404", "ratio": 0.25})
    assert (caught.value.code, caught.value.message) == ("command_failed", failed["error"])
    assert len(page.orders) == 1


def test_no_open_page_fails_no_performance_page(rig: OjRig) -> None:
    """[if] a valid browser tool call runs with no performance page open [then] it fails no_performance_page, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("preview_stop", {})
    assert caught.value.code == "no_performance_page"
