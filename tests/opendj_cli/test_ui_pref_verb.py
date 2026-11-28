"""Issue #10204: `opendj ui-pref <id> <value>` is the generic agent twin for a Settings catalog entry.

[if] an agent runs opendj ui-pref with a Settings id and a value [then] the bus gets one ui_pref command with the value typed, [else stop].
"""

from __future__ import annotations

import pytest

from apps.opendj_cli.catalog import VERBS
from apps.opendj_cli.verbs import describe_verbs, parse_invocation
from tests.opendj_cli import ts_contract

pytestmark = [pytest.mark.requirement("CUSTSCR-15869")]


def test_ui_pref_verb_builds_the_ui_pref_bus_command() -> None:
    """[if] opendj ui-pref library_density compact runs [then] the bus command type is ui_pref with that id and value, [else stop]."""
    assert VERBS["ui-pref"].command_type == "ui_pref"
    assert parse_invocation(["ui-pref", "library_density", "compact"]).command == {
        "type": "ui_pref",
        "id": "library_density",
        "value": "compact",
    }


@pytest.mark.parametrize(
    ("raw", "value"),
    [("true", True), ("false", False), ("-6", -6), ("2.5", 2.5), ("compact", "compact"), ("nan", "nan")],
)
def test_ui_pref_value_is_typed_for_the_page_check(raw: str, value: object) -> None:
    """[if] the value is true/false, a numeral or other text [then] it travels as a bool, a number or the text, [else stop]."""
    command = parse_invocation(["ui-pref", "some_id", raw]).command
    assert command["value"] == value
    assert type(command["value"]) is type(value)


def test_ui_pref_needs_an_id_and_a_value() -> None:
    """[if] ui-pref is given no value or an empty id [then] the CLI refuses before the bus, [else stop]."""
    with pytest.raises(Exception, match="value"):
        parse_invocation(["ui-pref", "library_density"])
    with pytest.raises(Exception, match="id"):
        parse_invocation(["ui-pref", "id=", "value=compact"])


def test_ui_pref_is_listed_and_matches_the_typescript_union() -> None:
    """[if] opendj --list-verbs runs [then] ui-pref is listed as ui_pref and the TS union carries id and value, [else stop]."""
    rows = {row["verb"]: row for row in describe_verbs()}
    assert rows["ui-pref"]["command"] == "ui_pref"
    assert "Settings catalog id" in rows["ui-pref"]["usage"]
    fields = ts_contract.command_fields()["ui_pref"]
    assert set(fields) == {"id", "value"}
    assert not any(fields.values()), "id and value are both required"
