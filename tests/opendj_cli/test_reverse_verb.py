"""DECKUX-16907: the ``reverse`` verb (rekordbox REV) drives the deck without the UI.

[if] ``opendj reverse 1 true`` is typed against a live page [then] it posts
``{"type": "reverse", "deck": 1, "enabled": true}`` and is confirmed off the
mirror's ``decks.1.reverse``, [else stop].
[if] ``opendj reverse 1 maybe`` is typed [then] it is a usage error, never a bus command, [else stop].
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.verbs import InvocationError, parse_invocation
from tests.opendj_cli.conftest import _EXECUTORS, Engine, blank_mirror
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

_COMMAND = {"type": "reverse", "deck": 1, "enabled": True}


def _reverse(mirror: dict[str, Any], command: dict[str, Any]) -> None:
    """Models setReverse: ``buildUiMirror`` publishes ``reverse`` per deck (DECKUX-16907).

    Registered here, not in conftest, so the shared fixture stays out of this change's affected tests.
    """

    mirror["decks"][str(command["deck"])]["reverse"] = command["enabled"]


@pytest.fixture(autouse=True)
def _page_executes_reverse(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(_EXECUTORS, "reverse", _reverse)


def test_reverse_parses_positional_and_named() -> None:
    assert parse_invocation(["reverse", "1", "true"]).command == _COMMAND
    assert parse_invocation(["reverse", "--deck", "1", "--enabled", "true"]).command == _COMMAND


def test_reverse_refuses_a_non_boolean() -> None:
    with pytest.raises(InvocationError):
        parse_invocation(["reverse", "1", "maybe"])


def test_reverse_mirror_round_trip() -> None:
    mirror = blank_mirror()
    assert "reverse" not in mirror["decks"]["1"]
    _EXECUTORS["reverse"](mirror, dict(_COMMAND))
    assert mirror["decks"]["1"]["reverse"] is True


def test_reverse_posts_the_bus_command_and_is_confirmed_by_the_mirror(
    engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    page = engine.page()
    page.start()
    try:
        exit_code = main(["--lock", str(engine.lock_path), "--json", "reverse", "1", "true"])
        document = json.loads(capsys.readouterr().out)
    finally:
        page.stop()
    assert exit_code == EXIT_CONFIRMED
    assert document["verdict"] == "confirmed"
    assert page.orders[0]["payload"] == _COMMAND
    assert page.mirror["decks"]["1"]["reverse"] is True


def test_reverse_with_a_bad_value_is_a_usage_error(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--lock", str(engine.lock_path), "reverse", "1", "maybe"]) == EXIT_FAILED
    assert "opendj:" in capsys.readouterr().err
