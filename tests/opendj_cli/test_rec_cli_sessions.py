"""#15631: ``opendj rec sessions`` lists the recorded set sessions through ``GET /api/sets``.

[if] opendj rec sessions sends another request, swallows its exit code, or takes extra words [then] fail, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.opendj_cli import EXIT_FAILED, api_cli, rec_cli

pytestmark = pytest.mark.requirement("SET-15971")


def _record_api(monkeypatch: pytest.MonkeyPatch, code: int) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(argv: list[str], *, as_json: bool = False, lock: Path | None = None) -> int:
        calls.append(list(argv))
        return code

    monkeypatch.setattr(api_cli, "run", run)
    return calls


@pytest.mark.parametrize("code", [0, 7])
def test_sessions_gets_api_sets_once_and_returns_its_exit_code(monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    calls = _record_api(monkeypatch, code)
    assert rec_cli.run(["sessions"]) == code
    assert calls == [["GET", "/api/sets"]]


def test_sessions_with_an_extra_word_fails_with_its_usage_and_no_call(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _record_api(monkeypatch, 0)
    assert rec_cli.run(["sessions", "extra"]) == EXIT_FAILED
    assert calls == []
    assert "usage: opendj rec sessions" in capsys.readouterr().err


def test_help_names_sessions(capsys: pytest.CaptureFixture[str]) -> None:
    rec_cli.run(["--help"])
    assert "opendj rec sessions" in capsys.readouterr().out
