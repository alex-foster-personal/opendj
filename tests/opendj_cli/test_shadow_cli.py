"""CLI and HTTP parity for shadow deck verbs (issue #15198)."""

from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from apps.opendj_cli.verbs import parse_invocation
from tests.opendj_cli.parity_support import _commands_app, http_order_command_async


@pytest.mark.requirement("STEMS-16181")
def test_shadow_start_cli_builds_bus_command() -> None:
    """[if] shadow_start args are valid [then] the bus command carries stable_id and part, [else stop]."""
    command = parse_invocation(["shadow_start", "5", "1", "track-a", "vocals"]).command
    assert command == {
        "type": "shadow_start",
        "shadow_deck": 5,
        "parent_deck": 1,
        "stable_id": "track-a",
        "part": "vocals",
    }


@pytest.mark.requirement("STEMS-16181")
def test_shadow_stop_cli_builds_bus_command() -> None:
    """[if] shadow_stop names deck 6 [then] the bus command matches, [else stop]."""
    assert parse_invocation(["shadow_stop", "6"]).command == {
        "type": "shadow_stop",
        "shadow_deck": 6,
    }


@pytest.mark.requirement("STEMS-16181")
def test_shadow_start_http_matches_cli_bus_shape() -> None:
    """[if] POST /commands carries shadow_start [then] it matches the CLI command, [else stop]."""
    cli = parse_invocation(["shadow_start", "5", "2", "fixture:1", "instrumental"]).command

    async def run() -> dict:
        app = _commands_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await http_order_command_async(
                client,
                {"single": {**cli}},
            )

    assert asyncio.run(run()) == cli


@pytest.mark.requirement("STEMS-16181")
def test_shadow_stop_http_matches_cli_bus_shape() -> None:
    """[if] POST /commands carries shadow_stop [then] it matches the CLI command, [else stop]."""
    cli = parse_invocation(["shadow_stop", "7"]).command

    async def run() -> dict:
        app = _commands_app()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await http_order_command_async(client, {"single": {**cli}})

    assert asyncio.run(run()) == cli
