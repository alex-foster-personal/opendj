"""#12280: ``opendj state`` reports a page's command refusal with the same stable code the page recorded.

The mirror below is the one the page published in
``apps/webui/frontend/tests/unit/performance-refusal-code.test.mjs`` after the
engine refused a keyboard fader move with ``invalid``: same text, same code. It
goes through a real engine on a loopback socket and the real CLI ``main``.

Regression lines:
  - if ``opendj state --json`` drops last_error_code or the deck code then broken
  - if ``opendj state`` text prints a refusal without its code then broken
  - if a cleared refusal still prints a code then broken
  - if a page that publishes no code reads as "no refusal" then broken
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from apps.opendj_cli import EXIT_CONFIRMED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.command_refusal import command_refusal_lines
from tests.opendj_cli.conftest import Engine, blank_mirror
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

RECORDED_TEXT = "EngineCommandError: fader: value 7 is out of range"


def _refused(mirror: dict[str, Any]) -> dict[str, Any]:
    mirror["last_error"] = RECORDED_TEXT
    mirror["last_error_code"] = "invalid"
    for deck_id, deck in mirror["decks"].items():
        deck["command_error"] = RECORDED_TEXT if deck_id == "1" else None
        deck["command_error_code"] = "invalid" if deck_id == "1" else None
    return mirror


def _run_state(engine: Engine, mirror: dict[str, Any], *flags: str) -> None:
    page = engine.page()
    page.mirror = mirror
    page.start()
    try:
        assert main(["--lock", str(engine.lock_path), *flags, "state"]) == EXIT_CONFIRMED
    finally:
        page.stop()


@pytest.mark.requirement("KEYB-14268")
def test_state_json_reports_the_page_refusal_code(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a page recorded a refused hotkey command [then] ``state --json`` carries its code and text, [else stop]."""
    _run_state(engine, _refused(blank_mirror()), "--json")
    body = json.loads(capsys.readouterr().out)
    assert body["last_error_code"] == "invalid"
    assert body["last_error"] == RECORDED_TEXT
    assert body["decks"]["1"]["command_error_code"] == "invalid"
    assert body["decks"]["2"]["command_error_code"] is None


@pytest.mark.requirement("KEYB-14268")
def test_state_text_prints_the_refusal_code_beside_its_text(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a page recorded a refused hotkey command [then] ``state`` prints the code before the text, [else stop]."""
    _run_state(engine, _refused(blank_mirror()))
    lines = capsys.readouterr().out.splitlines()
    assert f"command refusal: invalid - {RECORDED_TEXT}" in lines
    assert f"deck 1 command refusal: invalid - {RECORDED_TEXT}" in lines
    assert not any(line.startswith("deck 2 command refusal") for line in lines)


@pytest.mark.requirement("KEYB-14268")
def test_a_cleared_refusal_prints_none_and_no_deck_line() -> None:
    """[if] a later command succeeded and the page cleared the refusal [then] state prints none, no stale code, [else stop]."""
    mirror = _refused(blank_mirror())
    mirror["last_error"] = None
    mirror["last_error_code"] = None
    for deck in mirror["decks"].values():
        deck["command_error"] = None
        deck["command_error_code"] = None
    assert command_refusal_lines(mirror) == ["command refusal: none"]


@pytest.mark.requirement("KEYB-14268")
def test_a_page_without_the_code_field_reads_absent() -> None:
    """[if] an older page publishes no last_error_code [then] state says absent, never none, [else stop]."""
    assert command_refusal_lines(blank_mirror()) == ["command refusal: absent"]
