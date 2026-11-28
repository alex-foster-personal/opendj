"""OJ's stem mix tools against a real engine on loopback (oj_tool_rig) and a page that claims orders over HTTP.

[if] a stem mix tool sends a different order than the CLI or mixes stems unapproved [then] OJ changes the mix wrongly, [else stop].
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
from apps.opendj_cli.catalog import STEM_VALUES
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: Each stem mix tool and the bus verb it must name and send.
STEM_MIX_VERBS: dict[str, str] = {
    "stem_level": "stem_gain",
    "stem_mute": "stem_mute",
    "stem_solo": "stem_solo",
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


def test_every_stem_mix_tool_is_confirm_gated_and_names_its_verb(rig: OjRig) -> None:
    """[if] a stem mix tool is missing, not confirm-gated or hides its opendj verb [then] OJ mixes stems unapproved, [else stop]."""
    tools = {name: rig.tool(name) for name in STEM_MIX_VERBS}
    assert {name: tool.gate for name, tool in tools.items()} == dict.fromkeys(STEM_MIX_VERBS, "confirm")
    for name, verb in STEM_MIX_VERBS.items():
        assert f"CLI: opendj {verb} " in tools[name].description, name
        assert tools[name].parameters["properties"]["stem"]["enum"] == list(STEM_VALUES), name


def test_stem_mute_deck_1_vocal_true_posts_what_opendj_stem_mute_1_vocal_true_builds(rig: OjRig) -> None:
    """[if] stem_mute gets deck 1, stem vocal, enabled true [then] the page gets the order `opendj stem_mute 1 vocal true` builds, [else stop]."""
    expected = cli_order("stem_mute", "1", "vocal", "true")
    with Page(rig.base_url).open() as page:
        result = rig.run_tool("stem_mute", {"deck": 1, "stem": "vocal", "enabled": True})
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [expected]
    assert result == {"order": expected, "steps": [{"status": "succeeded"}]}


@pytest.mark.parametrize(
    ("name", "args", "tokens"),
    [
        ("stem_mute", {"deck": 3, "stem": "drums", "enabled": False}, ("stem_mute", "3", "drums", "false")),
        ("stem_solo", {"deck": 2, "stem": "bass", "enabled": True}, ("stem_solo", "2", "bass", "true")),
        ("stem_level", {"deck": 4, "stem": "instrumental", "value": 0.25}, ("stem_gain", "4", "instrumental", "0.25")),
        ("stem_level", {"deck": 1, "stem": "vocal", "value": 0}, ("stem_gain", "1", "vocal", "0")),
    ],
)
def test_each_stem_mix_tool_posts_the_cli_verb_order(
    rig: OjRig, name: str, args: dict[str, Any], tokens: tuple[str, ...]
) -> None:
    """[if] a stem mix tool runs with valid arguments [then] the page gets the order the matching opendj command builds, [else stop]."""
    with Page(rig.base_url).open() as page:
        rig.run_tool(name, args)
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [cli_order(*tokens)]


@pytest.mark.parametrize("stem", ["guitar", "VOCAL", "vocals", "", None, 1])
def test_a_stem_outside_the_catalog_fails_naming_the_allowed_stems(rig: OjRig, stem: object) -> None:
    """[if] a stem outside the catalog (e.g. guitar) is passed [then] it fails invalid_arguments naming the allowed stems, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("stem_mute", {"deck": 1, "stem": stem, "enabled": True})
    assert caught.value.code == "invalid_arguments"
    assert "|".join(STEM_VALUES) in caught.value.message
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure):
        rig.run_tool("stem_level", {"deck": 1, "stem": stem, "value": 0.5})
    assert page.orders == []


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("stem_mute", {"deck": 0, "stem": "vocal", "enabled": True}),
        ("stem_mute", {"deck": 5, "stem": "vocal", "enabled": True}),
        ("stem_solo", {"deck": True, "stem": "bass", "enabled": True}),
        ("stem_solo", {"deck": 1, "stem": "bass", "enabled": "true"}),
        ("stem_mute", {"deck": 1, "stem": "vocal"}),
        ("stem_level", {"deck": 1, "stem": "drums", "value": 1.5}),
        ("stem_level", {"deck": 1, "stem": "drums", "value": -0.1}),
        ("stem_level", {"deck": 1, "stem": "drums", "value": True}),
        ("stem_level", {"deck": 1, "stem": "drums", "value": "0.5"}),
    ],
)
def test_a_bad_deck_flag_or_level_fails_invalid_arguments_and_sends_nothing(
    rig: OjRig, name: str, args: dict[str, Any]
) -> None:
    """[if] a stem tool gets a deck outside 1..4, a level outside 0..1 or a wrong type [then] it fails invalid_arguments, no order, [else stop]."""
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"
    assert page.orders == []


def test_a_step_the_page_reports_failed_fails_command_failed(rig: OjRig) -> None:
    """[if] the page answers a stem order with a failed step [then] stem_solo fails command_failed with the page's error, [else stop]."""
    failed = {"status": "failed", "error": "stem_solo: deck 2 has no stems loaded"}
    with Page(rig.base_url, step=failed).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("stem_solo", {"deck": 2, "stem": "drums", "enabled": True})
    assert (caught.value.code, caught.value.message) == ("command_failed", "stem_solo: deck 2 has no stems loaded")
    assert len(page.orders) == 1


def test_no_open_page_fails_no_performance_page(rig: OjRig) -> None:
    """[if] a valid stem mix tool call runs with no performance page open [then] it fails no_performance_page, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("stem_level", {"deck": 1, "stem": "vocal", "value": 0.5})
    assert caught.value.code == "no_performance_page"
