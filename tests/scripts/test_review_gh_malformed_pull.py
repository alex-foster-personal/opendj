"""Malformed GitHub pull payloads fail closed as TriageError (issue #671, #15563).

[if] a malformed REST pull escapes review_gh as KeyError, TypeError or JSONDecodeError [then] these fail, [else stop].

Only `scripts.review_gh._run_gh`, the one `gh` process boundary, is replaced, so `_gh`
and its callers run for real (the convention test_review_lease.py follows).
"""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import pytest

from scripts import review_lease
from scripts.review_gh import TriageError, _pull_to_gh_view, pr_view_json

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "review_lease"
FIELDS = ("number", "headRefName", "headRefOid", "baseRefName", "labels")


def _pull(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["pull"]


def _fake_gh_boundary(monkeypatch: pytest.MonkeyPatch, answer) -> None:
    """Answer every `gh api` call with `answer(endpoint)` (a str is sent as is)."""

    def _fake_run_gh(args, _input_text, _env):
        assert args[0] == "api", f"unexpected gh call: {args!r}"
        out = answer(args[1])
        return subprocess.CompletedProcess(args, 0, out if isinstance(out, str) else json.dumps(out), "")

    monkeypatch.setenv("GH_REPO", "maintainer/music-dj-tools")
    monkeypatch.setattr("scripts.review_gh.require_gh_min_version", lambda: None)
    monkeypatch.setattr("scripts.review_gh._run_gh", _fake_run_gh)


@pytest.mark.parametrize(
    ("break_it", "field"),
    [
        (lambda pull: pull.pop("head"), "headRefName"),
        (lambda pull: pull.__setitem__("head", None), "headRefName"),
        (lambda pull: pull["labels"].append({"color": "ffffff"}), "labels"),
    ],
    ids=["head-missing", "head-null", "label-without-name"],
)
def test_malformed_pull_fields_raise_triage_error_naming_the_field(break_it, field: str) -> None:
    """[if] a pull lacks head, has a null head, or a nameless label [then] TriageError names the field, [else stop]."""
    pull = copy.deepcopy(_pull("parent_clear.json"))
    break_it(pull)
    with pytest.raises(TriageError, match=field):
        _pull_to_gh_view(pull, FIELDS)


def test_non_json_pull_answer_raises_triage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] gh answers a pull read with text that is not JSON [then] pr_view_json raises TriageError, [else stop]."""
    _fake_gh_boundary(monkeypatch, lambda _endpoint: "<html>502 Bad Gateway</html>")
    with pytest.raises(TriageError, match="not JSON"):
        pr_view_json("492", FIELDS)


def test_lease_check_exits_3_on_a_malformed_parent_pull(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] review_lease check meets a malformed parent pull [then] it returns 3 and says why on stderr, [else stop]."""
    leaf = _pull("leaf_stacked.json")
    parent = copy.deepcopy(_pull("parent_blocked.json"))
    parent["base"] = None

    def _answer(endpoint: str):
        if "/pulls?" in endpoint:
            return [[parent]]
        assert endpoint.endswith(f"/pulls/{leaf['number']}"), endpoint
        return leaf

    _fake_gh_boundary(monkeypatch, _answer)
    assert review_lease.main(["check", "--pr", str(leaf["number"])]) == 3
    err = capsys.readouterr().err
    assert f"GitHub pull #{parent['number']} is malformed" in err
    assert "baseRefName" in err
