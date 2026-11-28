"""REQHYG-03 audit reads the stored prompt_ask verdicts (issue #15545).

[if] the audit re-classifies, drops a stored verdict, or passes a row with none [then] these tests fail, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts import prompt_asks, prompt_asks_audit

pytestmark = pytest.mark.requirement("REQHYG-03")

IMPROVE = "Improve the waveform renderer"


def _row(text: str, verdict: dict[str, Any] | None) -> dict[str, Any]:
    row: dict[str, Any] = {"tool": "claude-code", "at": "2026-11-16T10:00:00Z", "text": text}
    if verdict is not None:
        row["prompt_ask"] = verdict
    return row


def _bearing(text: str, behaviour: bool) -> dict[str, Any]:
    return _row(text, {"behaviour_bearing": behaviour, "reason": "stored", "source": "llm"})


def _ledger(tmp_path: Path, rows: list[dict[str, Any]]) -> Path:
    path = tmp_path / "prompts.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _chatter_and_improve() -> list[dict[str, Any]]:
    return [
        _bearing(IMPROVE, True),
        _bearing("thanks", False),
        _bearing("looks good", False),
        _bearing("standing by", False),
    ]


def test_stored_behaviour_bearing_rows_are_audited_and_chatter_is_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] a stored verdict says behaviour_bearing true for Improve [then] it is audited and stored-false chatter is not, [else stop]."""
    result = prompt_asks_audit.audit(_chatter_and_improve())
    assert [row["text"] for row in result.audited] == [IMPROVE]
    assert result.unavailable == 0

    code = prompt_asks_audit.main(["--ledger", str(_ledger(tmp_path, _chatter_and_improve()))])
    out = capsys.readouterr().out
    assert code == 0
    assert IMPROVE in out
    for chatter in ("thanks", "looks good", "standing by"):
        assert chatter not in out


@pytest.mark.parametrize(
    "broken",
    [_row("Fix the deck clock", None), _row("Fix the deck clock", {"unavailable": "openrouter unreachable"})],
    ids=["no-verdict", "stored-unavailable"],
)
def test_a_row_without_a_usable_verdict_makes_the_run_unavailable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], broken: dict[str, Any]
) -> None:
    """[if] one row has no prompt_ask or a stored unavailable [then] the CLI prints UNAVAILABLE with the count and exits 3, [else stop]."""
    ledger = _ledger(tmp_path, [*_chatter_and_improve(), broken])
    code = prompt_asks_audit.main(["--ledger", str(ledger)])
    out = capsys.readouterr().out
    assert code == 3
    assert "UNAVAILABLE: 1 of 5 ledger row(s)" in out


def test_the_audit_never_calls_the_classifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] classify and _regex_verdict raise [then] the audit still completes from stored verdicts, [else stop]."""

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the audit must not classify")

    monkeypatch.setattr(prompt_asks, "classify", _boom)
    monkeypatch.setattr(prompt_asks, "_regex_verdict", _boom)
    assert prompt_asks_audit.main(["--ledger", str(_ledger(tmp_path, _chatter_and_improve()))]) == 0
    assert [row["text"] for row in prompt_asks_audit.audit(_chatter_and_improve()).audited] == [IMPROVE]
