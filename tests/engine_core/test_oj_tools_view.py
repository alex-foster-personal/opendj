"""OJ's view tools against a real engine on loopback (oj_tool_rig) and a page that claims orders over HTTP.

[if] a view tool sends a different order than the CLI or changes the view unapproved [then] OJ's screen drifts from the user's ask, [else stop].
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

#: Each view tool and the bus verb it must name and send.
VIEW_VERBS: dict[str, str] = {
    "view_layout_preset": "set_layout_preset",
    "view_skin": "set_skin",
    "view_wave_zoom": "set_wave_zoom",
    "view_waveform_design": "set_waveform_design",
    "view_waveform_overlay": "set_waveform_overlay",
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


def test_every_view_tool_is_confirm_gated_and_names_its_verb(rig: OjRig) -> None:
    """[if] a view tool is missing, not confirm-gated or hides its opendj verb [then] OJ changes the view unapproved, [else stop]."""
    tools = {name: rig.tool(name) for name in VIEW_VERBS}
    assert {name: tool.gate for name, tool in tools.items()} == dict.fromkeys(VIEW_VERBS, "confirm")
    for name, verb in VIEW_VERBS.items():
        assert f"CLI: opendj {verb} " in tools[name].description, name


def test_view_waveform_design_rgb_posts_what_opendj_set_waveform_design_rgb_builds(rig: OjRig) -> None:
    """[if] view_waveform_design gets design rgb [then] the page gets exactly the order `opendj set_waveform_design rgb` builds, [else stop]."""
    expected = cli_order("set_waveform_design", "rgb")
    with Page(rig.base_url).open() as page:
        result = rig.run_tool("view_waveform_design", {"design": "rgb"})
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [expected]
    assert result == {"order": expected, "steps": [{"status": "succeeded"}]}


@pytest.mark.parametrize(
    ("name", "args", "tokens"),
    [
        ("view_waveform_design", {"height": "half"}, ("set_waveform_design", "height=half")),
        ("view_waveform_design", {"design": "mono", "height": "full"}, ("set_waveform_design", "mono", "full")),
        ("view_waveform_overlay", {"overlay": "lyrics", "enabled": False}, ("set_waveform_overlay", "lyrics", "false")),
        (
            "view_waveform_overlay",
            {"overlay": "grid_lines", "value": "bars"},
            ("set_waveform_overlay", "grid_lines", "value=bars"),
        ),
        ("view_wave_zoom", {"zoom": 32}, ("set_wave_zoom", "32")),
        ("view_wave_zoom", {"zoom": "whole", "deck": 2}, ("set_wave_zoom", "whole", "2")),
        (
            "view_layout_preset",
            {"surface": "library", "preset": "crate-desk"},
            ("set_layout_preset", "library", "crate-desk"),
        ),
        (
            "view_layout_preset",
            {"surface": "performance", "preset": "auto"},
            ("set_layout_preset", "performance", "auto"),
        ),
        ("view_skin", {"skin": "light"}, ("set_skin", "light", "auto", "auto")),
        (
            "view_skin",
            {"skin": "mono-dev", "wave_palette": "blue", "wave_split_master": "on"},
            ("set_skin", "mono-dev", "blue", "on"),
        ),
    ],
)
def test_each_view_tool_posts_the_cli_verb_order(
    rig: OjRig, name: str, args: dict[str, Any], tokens: tuple[str, ...]
) -> None:
    """[if] a view tool runs with valid arguments [then] the page gets the order the matching opendj command builds, [else stop]."""
    with Page(rig.base_url).open() as page:
        rig.run_tool(name, args)
    assert [{order["kind"]: order["payload"]} for order in page.orders] == [cli_order(*tokens)]


@pytest.mark.parametrize("zoom", [3, "3", True, None])
def test_a_zoom_outside_the_ladder_fails_naming_the_allowed_zooms(rig: OjRig, zoom: object) -> None:
    """[if] view_wave_zoom gets zoom 3 [then] it fails invalid_arguments naming 4|8|16|32|64|whole and sends no order, [else stop]."""
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("view_wave_zoom", {"zoom": zoom})
    assert caught.value.code == "invalid_arguments"
    assert "4|8|16|32|64|whole" in caught.value.message
    assert page.orders == []


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("view_waveform_design", {}),
        ("view_waveform_design", {"design": "RGB"}),
        ("view_waveform_overlay", {"overlay": "lyrics"}),
        ("view_waveform_overlay", {"overlay": "lyrics", "enabled": "true"}),
        ("view_waveform_overlay", {"overlay": "lyrics", "enabled": True, "value": "bars"}),
        ("view_waveform_overlay", {"overlay": "grid_lines", "enabled": True}),
        ("view_waveform_overlay", {"overlay": "beats", "enabled": True}),
        ("view_wave_zoom", {"zoom": "8", "deck": 5}),
        ("view_layout_preset", {"surface": "library", "preset": "deck-grid"}),
        ("view_layout_preset", {"preset": "auto"}),
        ("view_skin", {}),
        ("view_skin", {"skin": "light", "wave_palette": "neon"}),
    ],
)
def test_bad_view_arguments_fail_invalid_arguments_and_send_nothing(
    rig: OjRig, name: str, args: dict[str, Any]
) -> None:
    """[if] a view tool gets a value off its catalog enum or a pairing the page refuses [then] invalid_arguments, no order, [else stop]."""
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool(name, args)
    assert caught.value.code == "invalid_arguments"
    assert page.orders == []


def test_a_step_the_page_reports_failed_fails_command_failed(rig: OjRig) -> None:
    """[if] the page answers a skin order with a failed step [then] view_skin fails command_failed with the page's error, [else stop]."""
    failed = {"status": "failed", "error": "set_skin: skin store unavailable"}
    with Page(rig.base_url, step=failed).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("view_skin", {"skin": "light"})
    assert (caught.value.code, caught.value.message) == ("command_failed", "set_skin: skin store unavailable")
    assert len(page.orders) == 1


def test_no_open_page_fails_no_performance_page(rig: OjRig) -> None:
    """[if] a valid view tool call runs with no performance page open [then] it fails no_performance_page, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        rig.run_tool("view_wave_zoom", {"zoom": "16"})
    assert caught.value.code == "no_performance_page"
