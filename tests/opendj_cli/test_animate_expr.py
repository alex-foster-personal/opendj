"""ANIM-03: the animate expression parser and ``animate_control`` order, held to the shared vectors."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli.animate import CONTROLS, AnimateExprError, animate_order, parse_animate_expr
from apps.opendj_cli.orders import ramp
from apps.opendj_cli.verbs import InvocationError, parse_duration, parse_invocation
from tests.opendj_cli import mcp_support
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

VECTORS: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "animate_expr_vectors.json").read_text()
)


@pytest.mark.requirement("ANIM-03")
@pytest.mark.parametrize("row", VECTORS["accept"], ids=lambda row: row["expr"] or "<empty>")
def test_valid_expression_parses_to_the_shared_ramp(row: dict[str, Any]) -> None:
    """[if] a shared accept row does not give its to and Duration [then] broken, [else stop]."""
    to, over = parse_animate_expr(row["expr"])
    assert to == row["to"]
    assert over == row["over"]


@pytest.mark.requirement("ANIM-03")
@pytest.mark.parametrize("row", VECTORS["refuse"], ids=lambda row: row["expr"] or "<empty>")
def test_invalid_expression_names_the_failing_token(row: dict[str, Any]) -> None:
    """[if] a shared refuse row is accepted, or names another token or message [then] broken, [else stop]."""
    with pytest.raises(AnimateExprError) as caught:
        parse_animate_expr(row["expr"])
    assert caught.value.token == row["token"]
    assert caught.value.reason == row["message"]
    expected = row["message"] if row["token"] is None else f'"{row["token"]}": {row["message"]}'
    assert str(caught.value) == expected


@pytest.mark.requirement("ANIM-03")
def test_animate_builds_the_same_order_as_the_cli_over_flag() -> None:
    """[if] animate 1 eq_low differs from `eq 1 low 0 --over 8bars --anchor next_downbeat` [then] broken, [else stop]."""
    cli = ramp(
        parse_invocation(["eq", "1", "low", "0"]),
        parse_duration("8bars", anchor="next_downbeat"),
    )
    assert animate_order(1, "eq_low", "0 --over 8bars --anchor next_downbeat") == cli


@pytest.mark.requirement("ANIM-03")
@pytest.mark.parametrize(
    ("deck", "control", "command"),
    [
        (2, "fader", {"type": "fader", "deck": 2, "value": 0.0}),
        (3, "filter", {"type": "filter", "deck": 3, "value": 0.0}),
        (1, "trim", {"type": "trim", "deck": 1, "value": 0.0}),
        (4, "stem_bass", {"type": "stem_gain", "deck": 4, "stem": "bass", "value": 0.0}),
        (None, "crossfader", {"type": "crossfader", "value": 0.0}),
    ],
)
def test_every_control_ramps_its_bus_command(
    deck: int | None, control: str, command: dict[str, Any]
) -> None:
    """[if] a control ramps another bus command than the one its dial sends [then] broken, [else stop]."""
    assert animate_order(deck, control, "0 --over 4beats")["ramp"]["command"] == command


@pytest.mark.requirement("ANIM-03")
@pytest.mark.parametrize(
    ("deck", "control", "message"),
    [
        (None, "eq_low", "eq_low needs deck 1..4, got None"),
        (5, "fader", "fader needs deck 1..4, got 5"),
        (1, "crossfader", "crossfader belongs to no deck; omit deck"),
        (1, "tempo", "unknown control 'tempo'; expected one of " + ", ".join(CONTROLS)),
    ],
)
def test_wrong_deck_or_control_is_refused(deck: int | None, control: str, message: str) -> None:
    """[if] an EQ without a deck, a crossfader with one, or an unknown control is accepted [then] broken, [else stop]."""
    with pytest.raises(InvocationError, match=f"^{re.escape(message)}$"):
        animate_order(deck, control, "0 --over 4beats")


@pytest.mark.requirement("ANIM-03")
def test_mcp_animate_control_posts_the_cli_ramp(engine: Any) -> None:
    """[if] animate_control does not post the same ramp order as `eq 1 low 0 --over 8bars --anchor next_downbeat` [then] broken, [else stop]."""
    page = engine.page()
    page.start()
    result = mcp_support.call_tool(
        engine.lock_path,
        "animate_control",
        {"deck": 1, "control": "eq_low", "expr": "0 --over 8bars --anchor next_downbeat"},
    )
    assert not result.is_error, mcp_support.tool_text(result)
    expected = animate_order(1, "eq_low", "0 --over 8bars --anchor next_downbeat")
    assert {"kind": "ramp", "payload": expected["ramp"]} in page.orders


@pytest.mark.requirement("ANIM-03")
def test_mcp_animate_control_refuses_a_bad_expression_offline(tmp_path: Path) -> None:
    """[if] a bad expression is not refused by name before any engine is looked up [then] broken, [else stop]."""
    result = mcp_support.call_tool(
        tmp_path / "no-engine.lock",
        "animate_control",
        {"deck": 1, "control": "eq_low", "expr": "@8 0"},
    )
    assert result.is_error
    document = json.loads(mcp_support.tool_text(result).split(": ", 1)[1])
    assert document["error"] == "usage"
    assert document["message"].startswith('"@8": expected a target value 0..1 first')
