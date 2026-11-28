"""``opendj track user-value``: the CLI twin of the user value routes (issue #7880).

Regression one-liners:
  - if `user-value <id> set bpm 128` does not PUT {"value": 128} with an undo session then broken
  - if `user-value <id> set genre Deep House` style text is not sent as a JSON string then broken
  - if `user-value <id> revert bpm` does not DELETE the value then broken
  - if a malformed call reaches the engine instead of printing usage then broken

[if] a user-value command runs [then] it calls the matching API, [else stop].
"""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from apps.opendj_cli import api_cli, track_cli

pytestmark = pytest.mark.requirement("LIBM-16964")
SID = "a" * 40
PATH = f"/api/v1/tracks/{SID}/user-values"
SESSION = ["-H", "X-Undo-Session:opendj-cli"]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def fake_run(argv: Sequence[str], *, as_json: bool = False) -> int:
        seen.append(list(argv))
        return 0

    monkeypatch.setattr(api_cli, "run", fake_run)
    return seen


def test_list_set_and_revert_call_the_user_value_routes(calls: list[list[str]]) -> None:
    for argv in ([], ["list"], ["set", "bpm", "128"], ["set", "genre", "Deep House"], ["revert", "bpm"]):
        assert track_cli.run(["user-value", SID, *argv], as_json=True) == 0
    assert calls == [
        ["GET", PATH],
        ["GET", PATH],
        ["PUT", f"{PATH}/bpm", *SESSION, "--json", '{"value": 128}'],
        ["PUT", f"{PATH}/genre", *SESSION, "--json", '{"value": "Deep House"}'],
        ["DELETE", f"{PATH}/bpm", *SESSION],
    ], "if user-value does not drive GET/PUT/DELETE on /user-values then broken"


@pytest.mark.parametrize(
    "argv",
    [["user-value"], ["user-value", SID, "set", "bpm"], ["user-value", SID, "wipe"], ["user-value", SID, "revert"]],
)
def test_a_malformed_user_value_prints_usage(calls: list[list[str]], argv: list[str]) -> None:
    assert track_cli.run(argv, as_json=True) != 0 and calls == [], (
        "if a malformed user-value reaches the engine then broken"
    )
