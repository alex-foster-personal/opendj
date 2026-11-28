"""``python -m apps.sets rec label``: the agent twin of the transition relabel route (SET-03).

[if] rec label posts another body, hides a route refusal, or calls HTTP with a bad index or no class [then] agents cannot relabel, [else stop].
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from apps.sets import rec_cli
from apps.sets.__main__ import main as sets_main

pytestmark = pytest.mark.requirement("SET-15900")


def _recording_call(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[tuple[str, str, Any]]:
    calls: list[tuple[str, str, Any]] = []

    def fake_call(base_url: str, method: str, path: str, body: Any = None, **_kwargs: Any) -> Any:
        assert base_url == "http://r"
        calls.append((method, path, body))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(rec_cli, "_call", fake_call)
    return calls


def test_label_posts_the_class_and_prints_the_answer(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] rec label runs for S, index 0, class blend [then] one POST carries blend and labeler agent and the answer prints, exit 0, [else stop]."""
    answer = {"ok": True, "idx": 0, "class": "blend"}
    calls = _recording_call(monkeypatch, answer)
    code = sets_main(
        ["rec", "label", "--base-url", "http://r", "--session-id", "S", "--index", "0", "--class", "blend"]
    )
    assert code == 0
    assert calls == [("POST", "/api/sets/S/transitions/0/label", {"class": "blend", "labeler": "agent"})]
    assert json.loads(capsys.readouterr().out) == answer


def test_a_route_refusal_prints_its_detail_and_fails(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the route answers 400 for an unknown class or index [then] the command prints that detail and exits 1, [else stop]."""
    detail = 'POST /api/sets/S/transitions/9/label: 400 {"detail":"transition index 9 out of range"}'
    calls = _recording_call(monkeypatch, rec_cli.RecCommandFailed(detail))
    code = sets_main(["rec", "label", "--base-url", "http://r", "--session-id", "S", "--index", "9", "--class", "nope"])
    assert code == 1
    assert len(calls) == 1
    captured = capsys.readouterr()
    assert detail in captured.err
    assert captured.out == ""


@pytest.mark.parametrize(
    ("argv", "named"),
    [
        (["--session-id", "S", "--index", "first", "--class", "blend"], "--index"),
        (["--session-id", "S", "--index", "0"], "--class"),
    ],
    ids=["non-integer-index", "missing-class"],
)
def test_argparse_refuses_a_bad_index_or_no_class_before_http(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, argv: list[str], named: str
) -> None:
    """[if] --index is not an integer or --class is missing [then] argparse refuses it before any HTTP call, [else stop]."""
    calls = _recording_call(monkeypatch, {"ok": True})
    with pytest.raises(SystemExit) as refused:
        sets_main(["rec", "label", "--base-url", "http://r", *argv])
    assert refused.value.code == 2
    assert named in capsys.readouterr().err
    assert calls == []
