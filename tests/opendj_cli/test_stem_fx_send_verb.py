"""STEMPERF-11663: the ``stem_fx_send`` verb (per-stem send into the colour FX input).

[if] ``opendj stem_fx_send --deck 1 --stem vocal --value 0.7`` is typed [then] it
builds the same bus command as the positional form, the page can ramp it with
``--over``, and the mirror model shows ``controls.vocal.fx_send``.
"""

from __future__ import annotations

import pytest

from apps.opendj_cli import EXIT_CONFIRMED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.catalog import RAMPABLE_TYPES
from apps.opendj_cli.verbs import parse_invocation
from tests.opendj_cli.conftest import _EXECUTORS, Engine, blank_mirror
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

_COMMAND = {"type": "stem_fx_send", "deck": 1, "stem": "vocal", "value": 0.7}


def test_stem_fx_send_parses_with_named_flags() -> None:
    flags = ["stem_fx_send", "--deck", "1", "--stem", "vocal", "--value", "0.7"]
    assert parse_invocation(flags).command == _COMMAND
    assert parse_invocation(["stem_fx_send", "1", "vocal", "0.7"]).command == _COMMAND


def test_stem_fx_send_is_rampable() -> None:
    assert "stem_fx_send" in RAMPABLE_TYPES


def test_stem_fx_send_mirror_round_trip() -> None:
    mirror = blank_mirror()
    _EXECUTORS["stem_fx_send"](mirror, dict(_COMMAND))
    assert mirror["decks"]["1"]["stems"]["controls"]["vocal"]["fx_send"] == 0.7


def test_stem_fx_send_ramps_over_one_bar(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    page = engine.page()
    page.start()
    try:
        exit_code = main(
            [
                "--lock",
                str(engine.lock_path),
                "stem_fx_send",
                "--deck",
                "1",
                "--stem",
                "vocal",
                "--value",
                "0.7",
                "--over",
                "1bar",
            ]
        )
    finally:
        page.stop()
    assert exit_code == EXIT_CONFIRMED, capsys.readouterr().err
    order = page.orders[0]
    assert order["kind"] == "ramp"
    assert order["payload"]["command"]["type"] == "stem_fx_send"
    assert order["payload"]["over"]["unit"] == "bars"
    assert order["payload"]["over"]["n"] == 1
