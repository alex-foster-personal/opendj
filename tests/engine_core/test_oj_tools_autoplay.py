"""OJ's Auto DJ tools against a real engine on loopback (oj_tool_rig) and a page that claims orders over HTTP.

[if] an autoplay tool sends a different order than the CLI or flips AutoPlay unapproved [then] OJ hijacks the set, [else stop].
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
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: Each write tool and the bus verb it must name and send.
WRITE_VERBS: dict[str, str] = {
    "autoplay_set": "autoplay",
    "autoplay_arm_next": "auto_play_next_arm",
    "autoplay_decide_now": "auto_play_decide_now",
    "autoplay_cancel_next": "auto_play_next_cancel",
}
DECISION = {"phase": "scheduled", "track": "oj-002"}


@dataclass
class Page:
    """The performance page: publishes ``mirror``, claims each order and answers it with ``step``."""

    base: str
    step: dict[str, Any] = field(default_factory=lambda: {"status": "succeeded"})
    mirror: dict[str, Any] = field(default_factory=lambda: {"client_open": True, "decks": {"1": {"playing": False}}})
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
        assert httpx.put(f"{self.base}/api/v1/state/ui-mirror", json=self.mirror).status_code == 202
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


def posted(page: Page) -> list[dict[str, Any]]:
    return [{order["kind"]: order["payload"]} for order in page.orders]


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with oj_rig(tmp_path) as running:
        yield running


def test_decision_is_read_and_every_write_is_confirm_gated_naming_its_verb(rig: OjRig) -> None:
    """[if] autoplay_decision is not read, a write is not confirm or hides its opendj verb [then] OJ acts unapproved, [else stop]."""
    assert rig.tool("autoplay_decision").gate == "read"
    assert {name: rig.tool(name).gate for name in WRITE_VERBS} == dict.fromkeys(WRITE_VERBS, "confirm")
    for name, verb in WRITE_VERBS.items():
        assert f"CLI: opendj {verb}" in rig.tool(name).description, name
    assert "CLI: opendj dj autoplay-decision" in rig.tool("autoplay_decision").description


def test_autoplay_set_false_posts_by_user_true_as_opendj_autoplay_false_by_user_true_builds(rig: OjRig) -> None:
    """[if] autoplay_set gets enabled false [then] the order carries by_user true and equals `opendj autoplay false by_user=true`, [else stop]."""
    expected = cli_order("autoplay", "false", "by_user=true")
    with Page(rig.base_url).open() as page:
        result = rig.run_tool("autoplay_set", {"enabled": False})
    assert posted(page) == [expected]
    assert expected["single"]["by_user"] is True
    # OJ8: the result also carries the room read-back.
    assert {key: value for key, value in result.items() if key != "room"} == {
        "order": expected,
        "steps": [{"status": "succeeded"}],
    }
    assert "room" in result


@pytest.mark.parametrize(
    ("name", "args", "tokens"),
    [
        ("autoplay_set", {"enabled": True}, ("autoplay", "true", "by_user=true")),
        ("autoplay_arm_next", {}, ("auto_play_next_arm",)),
        (
            "autoplay_arm_next",
            {"intent": "energy_up", "out_deck": 1, "in_deck": 2, "from_ms": 64000},
            ("auto_play_next_arm", "intent=energy_up", "out_deck=1", "in_deck=2", "from_ms=64000"),
        ),
        ("autoplay_decide_now", {}, ("auto_play_decide_now",)),
        ("autoplay_cancel_next", {}, ("auto_play_next_cancel",)),
    ],
)
def test_each_write_posts_the_cli_verb_order(
    rig: OjRig, name: str, args: dict[str, Any], tokens: tuple[str, ...]
) -> None:
    """[if] an autoplay write runs with valid arguments [then] the page gets the order the matching opendj command builds, [else stop]."""
    with Page(rig.base_url).open() as page:
        rig.run_tool(name, args)
    assert posted(page) == [cli_order(*tokens)]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("autoplay_set", {}),
        ("autoplay_set", {"enabled": "false"}),
        ("autoplay_set", {"enabled": 0}),
        ("autoplay_arm_next", {"intent": "faster"}),
        ("autoplay_arm_next", {"out_deck": 5}),
        ("autoplay_arm_next", {"in_deck": True}),
        ("autoplay_arm_next", {"from_ms": -1}),
    ],
)
def test_a_bad_argument_fails_invalid_arguments_before_any_request(rig: OjRig, name: str, args: dict[str, Any]) -> None:
    """[if] an autoplay write gets a wrong enabled, intent, deck or from_ms [then] it fails invalid_arguments, no order sent, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure):
        rig.run_tool(name, args)
    assert page.orders == []


def test_a_step_the_page_reports_failed_fails_command_failed(rig: OjRig) -> None:
    """[if] the page answers autoplay off with a failed step [then] autoplay_set fails command_failed with its error, [else stop]."""
    failed = {"status": "failed", "error": "autoplay: refused"}
    with Page(rig.base_url, step=failed).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("autoplay_set", {"enabled": False})
    assert (caught.value.code, caught.value.message) == ("command_failed", "autoplay: refused")
    assert len(page.orders) == 1


def test_a_write_with_no_open_page_fails_no_performance_page(rig: OjRig) -> None:
    """[if] autoplay_cancel_next runs with no performance page open [then] it fails no_performance_page, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("autoplay_cancel_next", {})
    assert caught.value.code == "no_performance_page"


def test_decision_with_no_page_fails_engine_error_naming_409(rig: OjRig) -> None:
    """[if] autoplay_decision runs before any page published a mirror [then] it fails engine_error naming 409, not a crash, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("autoplay_decision", {})
    assert caught.value.code == "engine_error"
    assert "-> 409" in caught.value.message and "no_performance_page" in caught.value.message


def test_decision_with_nothing_armed_returns_the_routes_null_answer(rig: OjRig) -> None:
    """[if] autoplay_decision runs with a page open and nothing armed [then] it returns the route's null decision, [else stop]."""
    with Page(rig.base_url).open() as page:
        result = rig.run_tool("autoplay_decision", {})
    assert result == {"autoplay_decision": None}
    assert page.orders == []


def test_decision_reads_back_what_the_page_published(rig: OjRig) -> None:
    """[if] the page published an AutoPlay decision [then] autoplay_decision returns it unchanged and sends no order, [else stop]."""
    mirror = {"client_open": True, "decks": {"1": {"playing": True}}, "autoplay_decision": DECISION}
    with Page(rig.base_url, mirror=mirror).open() as page:
        result = rig.run_tool("autoplay_decision", {})
    assert result == {"autoplay_decision": DECISION}
    assert page.orders == []
