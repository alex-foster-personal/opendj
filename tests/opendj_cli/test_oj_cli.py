"""`opendj oj approvals` and its MCP twin reach the approval-modes route (OJ-15336)."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import pytest

from apps.opendj_cli import api_cli, oj_cli


def _captured(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    seen: list[list[str]] = []

    def fake_run(rest: Sequence[str], **_kw: Any) -> int:
        seen.append(list(rest))
        return 0

    monkeypatch.setattr(api_cli, "run", fake_run)
    return seen


@pytest.mark.requirement("OJ-15336")
def test_approvals_reads_sets_and_clears(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the CLI cannot read, set or clear the ticks [then] an agent cannot do what the button does, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["approvals"]) == 0
    assert oj_cli.run(["approvals", "set", "playback", "decks"]) == 0
    assert oj_cli.run(["approvals", "set", "none"]) == 0
    assert seen[0] == ["GET", oj_cli.APPROVALS_PATH]
    assert seen[1][:2] == ["PUT", oj_cli.APPROVALS_PATH] and json.loads(seen[1][3]) == {
        "preapproved": ["playback", "decks"]
    }
    assert json.loads(seen[2][3]) == {"preapproved": []}


@pytest.mark.requirement("OJ-15336")
def test_a_malformed_invocation_is_a_usage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] 'opendj oj approvals set' with no group clears the ticks [then] a typo silently asks for everything, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run([]) == 2
    assert oj_cli.run(["approvals", "set"]) == 2
    assert oj_cli.run(["approvals", "tick", "playback"]) == 2
    assert seen == []


@pytest.mark.requirement("OJ-16233")
def test_approvals_set_all_sends_all(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] 'opendj oj approvals set all' sends a fixed list [then] a later new tick is off for the agent's owner, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["approvals", "set", "all"]) == 0
    assert json.loads(seen[0][3]) == {"preapproved": "all"}


@pytest.mark.requirement("OJ-16261b")
def test_duties_lists_shows_and_cancels(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the CLI cannot list, read or stop a duty [then] an agent cannot see or stop what OJ is watching, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["duties"]) == 0
    assert oj_cli.run(["duties", "show", "duty-1"]) == 0
    assert oj_cli.run(["duties", "cancel", "duty-1"]) == 0
    assert seen == [
        ["GET", oj_cli.DUTIES_PATH],
        ["GET", f"{oj_cli.DUTIES_PATH}/duty-1"],
        ["POST", f"{oj_cli.DUTIES_PATH}/duty-1/cancel"],
    ]
    assert oj_cli.run(["duties", "cancel"]) == 2


@pytest.mark.requirement("OJ-16261")
def test_plan_reads_and_clears(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the CLI cannot read or clear OJ's plan [then] an agent cannot see what OJ means to do, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["plan"]) == 0
    assert oj_cli.run(["plan", "clear"]) == 0
    assert seen == [["GET", oj_cli.PLAN_PATH], ["DELETE", oj_cli.PLAN_PATH]]
    assert oj_cli.run(["plan", "bogus"]) == 2


@pytest.mark.requirement("OJ-16264")
def test_conversation_reads_and_starts_new(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the CLI cannot read the whole chat or start a new one [then] agents read a clipped mirror, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["conversation"]) == 0
    assert oj_cli.run(["conversation", "new"]) == 0
    assert seen == [["GET", oj_cli.CONVERSATION_PATH], ["DELETE", oj_cli.CONVERSATION_PATH]]
    assert oj_cli.run(["conversation", "bogus"]) == 2


@pytest.mark.requirement("OJ-16263")
def test_model_reads_and_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] 'opendj oj model' cannot read or set OJ's model [then] agents cannot do what Settings does, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["model"]) == 0
    assert oj_cli.run(["model", "set", "google/gemini-3.7-flash"]) == 0
    assert oj_cli.run(["model", "set"]) == 2
    assert seen[0] == ["GET", oj_cli.MODEL_PATH]
    assert seen[1][:2] == ["PUT", oj_cli.MODEL_PATH] and json.loads(seen[1][3]) == {"model": "google/gemini-3.7-flash"}


@pytest.mark.requirement("OJ-16253")
def test_feedback_and_memory_reach_their_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the CLI cannot read or move feedback or edit memory [then] agents cannot work the log, [else stop]."""
    seen = _captured(monkeypatch)
    assert oj_cli.run(["feedback", "--state", "new"]) == 0
    assert oj_cli.run(["feedback", "set", "3", "filed", "PR 1"]) == 0
    assert oj_cli.run(["memory", "add", "likes", "vocals"]) == 0
    assert oj_cli.run(["memory", "forget", "2"]) == 0
    assert seen[0] == ["GET", f"{oj_cli.FEEDBACK_PATH}?state=new"]
    assert seen[1][:2] == ["PATCH", f"{oj_cli.FEEDBACK_PATH}/3"]
    assert json.loads(seen[1][3]) == {"state": "filed", "note": "PR 1"}
    assert json.loads(seen[2][3]) == {"text": "likes vocals"}
    assert seen[3] == ["DELETE", f"{oj_cli.MEMORY_PATH}/2"]
    assert oj_cli.run(["feedback", "--bogus", "x"]) == 2


@pytest.mark.requirement("OJ-16805")
def test_skills_verbs_reach_their_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """[if] an agent cannot list, save, rename, delete or restore a skill from the CLI [then] the editor has no agent twin, [else stop]."""
    seen = _captured(monkeypatch)
    body = tmp_path / "body.md"
    body.write_text("1. One.\n", encoding="utf-8")
    base = oj_cli.SKILLS_PATH
    assert oj_cli.run(["skills"]) == 0
    assert oj_cli.run(["skills", "show", "build-a-set"]) == 0
    assert oj_cli.run(["skills", "save", "build-a-set", "Use when x", str(body)]) == 0
    assert oj_cli.run(["skills", "rename", "build-a-set", "make-a-set"]) == 0
    assert oj_cli.run(["skills", "history", "make-a-set"]) == 0
    assert oj_cli.run(["skills", "restore", "make-a-set", "2"]) == 0
    assert oj_cli.run(["skills", "delete", "make-a-set"]) == 0
    assert oj_cli.run(["skills", "lint", "x", "Use when x", str(body)]) == 0
    assert seen[0] == ["GET", base]
    assert seen[1] == ["GET", f"{base}/build-a-set"]
    assert seen[2][:2] == ["PUT", f"{base}/build-a-set"]
    assert json.loads(seen[2][3]) == {"description": "Use when x", "body": "1. One.\n"}
    assert seen[3][:2] == ["POST", f"{base}/build-a-set/rename"] and json.loads(seen[3][3]) == {"to": "make-a-set"}
    assert seen[4] == ["GET", f"{base}/make-a-set/history"]
    assert json.loads(seen[5][3]) == {"version": 2}
    assert seen[6] == ["DELETE", f"{base}/make-a-set"]
    assert seen[7][:2] == ["POST", f"{base}/lint"]
    assert oj_cli.run(["skills", "save", "only-a-name"]) == 2
