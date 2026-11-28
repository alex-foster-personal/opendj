"""OJ's deck sync tools against a real engine on loopback (oj_tool_rig) and a page that claims orders over HTTP.

[if] a deck sync tool sends a different order than the CLI or syncs a deck unapproved [then] OJ drifts the mix, [else stop].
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
from apps.opendj_cli.catalog import KEY_SYNC_MODE_VALUES
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

#: Each deck sync tool and the bus verb it must name and send.
SYNC_VERBS: dict[str, str] = {
    "deck_beat_sync": "beat_sync",
    "deck_key_shift": "key_shift",
    "deck_key_sync": "key_sync",
    "deck_master": "master",
    "deck_tempo": "tempo",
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


def test_every_deck_sync_tool_is_confirm_gated_and_names_its_verb(rig: OjRig) -> None:
    """[if] a deck sync tool is missing, not confirm-gated or hides its opendj verb [then] OJ syncs decks unapproved, [else stop]."""
    tools = {name: rig.tool(name) for name in SYNC_VERBS}
    assert {name: tool.gate for name, tool in tools.items()} == dict.fromkeys(SYNC_VERBS, "confirm")
    for name, verb in SYNC_VERBS.items():
        assert f"CLI: opendj {verb} " in tools[name].description, name


def test_deck_beat_sync_deck_2_on_posts_what_opendj_beat_sync_2_true_builds(rig: OjRig) -> None:
    """[if] deck_beat_sync gets deck 2 enabled true [then] the page gets exactly the order `opendj beat_sync 2 true` builds, [else stop]."""
    expected = cli_order("beat_sync", "2", "true")
    with Page(rig.base_url).open() as page:
        result = rig.run_tool("deck_beat_sync", {"deck": 2, "enabled": True})
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [expected]
    assert result == {"order": expected, "steps": [{"status": "succeeded"}]}


@pytest.mark.parametrize(
    ("name", "args", "tokens"),
    [
        ("deck_tempo", {"deck": 1, "ratio": 1.02}, ("tempo", "1", "1.02")),
        ("deck_beat_sync", {"deck": 3, "enabled": False}, ("beat_sync", "3", "false")),
        ("deck_key_sync", {"deck": 3, "enabled": True}, ("key_sync", "3", "true")),
        (
            "deck_key_sync",
            {"deck": 2, "enabled": True, "mode": "relative", "target": 1},
            ("key_sync", "deck=2", "enabled=true", "mode=relative", "target=1"),
        ),
        (
            "deck_key_sync",
            {"deck": 4, "enabled": True, "target": "master"},
            ("key_sync", "deck=4", "enabled=true", "target=master"),
        ),
        ("deck_master", {"deck": 1}, ("master", "1")),
        ("deck_key_shift", {"deck": 2, "semitones": -3}, ("key_shift", "2", "-3")),
    ],
)
def test_each_deck_sync_tool_posts_the_cli_verb_order(
    rig: OjRig, name: str, args: dict[str, Any], tokens: tuple[str, ...]
) -> None:
    """[if] a deck sync tool runs with valid arguments [then] the page gets the order the matching opendj command builds, [else stop]."""
    with Page(rig.base_url).open() as page:
        rig.run_tool(name, args)
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [cli_order(*tokens)]


def test_key_sync_mode_nearest_fails_invalid_arguments_naming_the_allowed_modes(rig: OjRig) -> None:
    """[if] deck_key_sync gets mode nearest [then] it fails invalid_arguments naming every allowed mode, no order sent, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("deck_key_sync", {"deck": 3, "enabled": True, "mode": "nearest"})
    assert caught.value.code == "invalid_arguments"
    assert all(mode in caught.value.message for mode in KEY_SYNC_MODE_VALUES), caught.value.message
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure):
        rig.run_tool("deck_key_sync", {"deck": 3, "enabled": True, "mode": "nearest"})
    assert page.orders == []


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("deck_master", {"deck": 0}),
        ("deck_master", {"deck": 5}),
        ("deck_master", {"deck": True}),
        ("deck_beat_sync", {"deck": 1, "enabled": "true"}),
        ("deck_tempo", {"deck": 1, "ratio": 0}),
        ("deck_tempo", {"deck": 1, "ratio": "1.02"}),
        ("deck_key_shift", {"deck": 1, "semitones": 13}),
        ("deck_key_shift", {"deck": 1, "semitones": 1.5}),
        ("deck_key_sync", {"deck": 1, "enabled": True, "target": 5}),
        ("deck_key_sync", {"deck": 1, "enabled": True, "target": 1}),
        ("deck_key_sync", {"deck": 1, "enabled": True, "target": True}),
    ],
)
def test_a_bad_deck_or_value_fails_invalid_arguments_and_sends_nothing(
    rig: OjRig, name: str, args: dict[str, Any]
) -> None:
    """[if] a deck sync tool gets a bad deck, ratio, shift, target or type [then] it fails invalid_arguments, no order, [else stop]."""
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"
    assert page.orders == []


def test_a_step_the_page_reports_failed_fails_command_failed(rig: OjRig) -> None:
    """[if] the page answers a tempo order with a failed step [then] deck_tempo fails command_failed with the page's error, [else stop]."""
    failed = {"status": "failed", "error": "tempo: ratio 1.5 is outside deck 1's pitch range"}
    with Page(rig.base_url, step=failed).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("deck_tempo", {"deck": 1, "ratio": 1.5})
    assert (caught.value.code, caught.value.message) == ("command_failed", failed["error"])
    assert len(page.orders) == 1


def test_no_open_page_fails_no_performance_page(rig: OjRig) -> None:
    """[if] a valid deck sync tool call runs with no performance page open [then] it fails no_performance_page, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("deck_master", {"deck": 2})
    assert caught.value.code == "no_performance_page"
