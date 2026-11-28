"""A lander bundle train is charged against its members' bundle charge files.

- [if] a lander-train PR (opendj-devops-trunk-merge[bot], same repo) is charged with its own number and lander-train/ ref [then] every member's bundle growth reads as over an allowance of 0 and the train is red (9 of 9 trains Thu 12 Nov 2026, #13478), [else stop].
- [if] a train body lists no '- #N at <sha>' member lines, or a member branch cannot be read [then] the step must fail, never fall back to an allowance of 0 or unlimited, [else stop].
- [if] any other PR (a human branch, or a lander-train/ ref from another author) gets anything but '<number>,<head_ref>' [then] its own charge files stop counting, [else stop].
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from scripts.ci_bundle_train_own_ids import (
    TrainOwnIdsError,
    main,
    own_ids_for_members,
    parse_member_numbers,
)

pytestmark = pytest.mark.requirement("CIPAR-13518")

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
TRAIN_BODY_13478 = (
    "Lander merge train 20261112T083405Z: one CI run over these PRs merged onto main, in order.\n\n"
    "- #13453 at 620e202f16bf\n\n"
    "CI-Tests: tests/skins/test_dj_tech_mix_101_panel.py -- position error\n"
)
TRUST = (
    "github.event.pull_request.head.repo.full_name == github.repository"
    " && startsWith(github.head_ref, 'lander-train/')"
    " && github.event.pull_request.user.login == 'opendj-devops-trunk-merge[bot]'"
)


class _PullsHandler(BaseHTTPRequestHandler):
    """Serves ``/repos/o/r/pulls/<n>`` like the GitHub REST API; records each request."""

    refs: dict[int, str] = {101: "af--a", 202: "af--cloud-202--b"}
    seen: list[tuple[str, str | None, str | None]] = []

    def do_GET(self) -> None:
        """Answer a known member with its head ref, anything else with a 404."""
        type(self).seen.append((self.path, self.headers.get("Authorization"), self.headers.get("Accept")))
        prefix = "/repos/o/r/pulls/"
        number = int(self.path[len(prefix) :]) if self.path.startswith(prefix) else -1
        if number not in self.refs:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"message": "Not Found"}')
            return
        payload = json.dumps({"number": number, "head": {"ref": self.refs[number]}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def github_api() -> Iterator[str]:
    """A local HTTP server standing in for the GitHub REST API; yields its base URL."""
    _PullsHandler.seen = []
    server = HTTPServer(("127.0.0.1", 0), _PullsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _train_env(monkeypatch: pytest.MonkeyPatch, output: Path, api_url: str, body: str) -> None:
    """Set the env main() reads for a trusted train run against api_url."""
    for name, value in {
        "GITHUB_OUTPUT": str(output),
        "PR_BODY": body,
        "GITHUB_REPOSITORY": "o/r",
        "GH_TOKEN": "tok",
        "GITHUB_API_URL": api_url,
    }.items():
        monkeypatch.setenv(name, value)


def _frontend_steps() -> dict[str, dict]:
    jobs = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))["jobs"]
    return {step["id"]: step for step in jobs["frontend"]["steps"] if "id" in step}


def test_member_lines_parse_from_a_real_train_body_and_multi_member_bodies() -> None:
    assert parse_member_numbers(TRAIN_BODY_13478) == [13453]
    body = "intro\n- #101 at abcdef1\n- #202 at 0123456789ab\n- #101 at abcdef1\nCI-Wide-Reason: (#101, #202)\n"
    assert parse_member_numbers(body) == [101, 202]


@pytest.mark.parametrize(
    "body", ["", "Lander merge train x\n\nCI-Wide-Reason: union of 0 PRs\n", "#13453 at 620e202f16bf"]
)
def test_a_train_body_without_member_lines_fails_closed(body: str) -> None:
    with pytest.raises(TrainOwnIdsError, match="lists no members"):
        parse_member_numbers(body)


def test_member_ids_pair_each_number_with_its_head_branch() -> None:
    refs = {101: "af--a", 202: "af--cloud-202--b"}
    assert own_ids_for_members([101, 202], refs.__getitem__) == "101,af--a,202,af--cloud-202--b"
    with pytest.raises(TrainOwnIdsError, match="#303 has no head branch"):
        own_ids_for_members([303], lambda _n: "")


def test_main_fails_closed_on_an_empty_body_and_writes_no_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "out"
    output.touch()
    for name, value in {
        "GITHUB_OUTPUT": str(output),
        "PR_BODY": "no members here",
        "GITHUB_REPOSITORY": "o/r",
        "GH_TOKEN": "t",
    }.items():
        monkeypatch.setenv(name, value)
    assert main() == 1
    assert "::error title=Bundle budgets::" in capsys.readouterr().out
    assert output.read_text() == ""


def test_workflow_resolves_member_ids_only_for_a_trusted_train_and_keeps_other_prs_unchanged() -> None:
    steps = _frontend_steps()
    own, verdict = steps["bundle-own"], steps["bundle-verdict"]
    assert own["if"] == f"github.event_name == 'pull_request' && {TRUST}"
    assert own["run"] == "python3 -m scripts.ci_bundle_train_own_ids"
    assert own["env"]["PR_BODY"] == "${{ github.event.pull_request.body }}"
    assert "continue-on-error" not in own
    env = verdict["env"]
    assert env["OWN_IDS"] == "${{ github.event.pull_request.number }},${{ github.head_ref }}"
    assert env["IS_LANDER_TRAIN"] == f"${{{{ github.event_name == 'pull_request' && {TRUST} }}}}"
    assert env["TRAIN_OWN_IDS"] == "${{ steps.bundle-own.outputs.ids }}"
    run = verdict["run"]
    guard = 'if [ "$IS_LANDER_TRAIN" = "true" ]; then'
    assert guard in run and run.index(guard) < run.index("check-bundle-size.sh")
    assert '[ -n "$TRAIN_OWN_IDS" ] || {' in run
    assert 'OWN_IDS="$TRAIN_OWN_IDS"' in run
    assert '--own "$OWN_IDS"' in run


def test_main_resolves_member_branches_through_the_real_rest_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], github_api: str
) -> None:
    """main() reads each member's head ref over real urllib HTTP and appends ids= to GITHUB_OUTPUT."""
    output = tmp_path / "out"
    output.write_text("before=1\n")
    _train_env(monkeypatch, output, github_api, "train\n- #101 at abcdef1\n- #202 at 0123456789ab\n")
    assert main() == 0
    assert output.read_text() == "before=1\nids=101,af--a,202,af--cloud-202--b\n"
    assert "::notice title=Bundle budgets::" in capsys.readouterr().out
    assert _PullsHandler.seen == [
        ("/repos/o/r/pulls/101", "Bearer tok", "application/vnd.github+json"),
        ("/repos/o/r/pulls/202", "Bearer tok", "application/vnd.github+json"),
    ]


def test_main_fails_closed_when_the_rest_api_cannot_read_a_member(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], github_api: str
) -> None:
    """A 404 from the real REST lookup fails the step and writes no ids."""
    output = tmp_path / "out"
    output.touch()
    _train_env(monkeypatch, output, github_api, "- #101 at abcdef1\n- #999 at abcdef1\n")
    assert main() == 1
    assert "could not read member #999 from the GitHub API" in capsys.readouterr().out
    assert output.read_text() == ""
