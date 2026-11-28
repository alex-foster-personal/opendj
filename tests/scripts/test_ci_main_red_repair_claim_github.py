"""GitHub coordination coverage for main-red repair claims."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from scripts.ci_main_red_repair_claim import (
    GITHUB_RELEASE_MARKER,
    ClaimRecord,
    GithubCoordinationError,
    claim_file_paths,
    claim_key,
    parse_github_active_claims,
    parse_github_claim_thread,
    release,
    reset_gh_executable_cache,
    set_gh_runner,
    try_claim,
)
from scripts.ci_main_red_repair_claim_config import claim_labels
from scripts.ci_main_red_repair_claim_file import load_file_claims
from scripts.ci_main_red_repair_claim_github import flatten_github_pages
from tests.scripts.gh_main_red_repair_claim_replay import install_main_red_repair_gh_replay
from tests.scripts.main_red_repair_claim_support import _red


def test_flatten_github_pages_handles_slurp_shape() -> None:
    page_one = [{"id": 1, "body": "a"}]
    page_two = [{"id": 2, "body": "b"}]
    assert flatten_github_pages([page_one, page_two]) == page_one + page_two
    assert flatten_github_pages(page_one) == page_one


def test_parse_github_claim_thread_earliest_comment_id_wins() -> None:
    payload_early = json.dumps(
        {
            "main_sha": "a" * 40,
            "identities_key": "early",
            "owner": "owner-early",
            "claimed_at_unix": 1.0,
            "identities": ["id:FAILED x"],
        }
    )
    payload_late = json.dumps(
        {
            "main_sha": "a" * 40,
            "identities_key": "late",
            "owner": "owner-late",
            "claimed_at_unix": 2.0,
            "identities": ["id:FAILED x"],
        }
    )
    comments = [
        {
            "id": 100,
            "created_at": "2026-01-01T00:00:00Z",
            "body": f"<!-- main-red-repair-claim v1 -->\n{payload_early}",
        },
        {
            "id": 200,
            "created_at": "2026-01-01T00:01:00Z",
            "body": f"<!-- main-red-repair-claim v1 -->\n{payload_late}",
        },
    ]
    winner = parse_github_claim_thread(comments)
    assert winner is not None and winner.owner == "owner-early"


def test_parse_github_claim_thread_release_clears() -> None:
    payload = json.dumps(
        {
            "main_sha": "a" * 40,
            "identities_key": "abc",
            "owner": "agent-1",
            "claimed_at_unix": 1.0,
            "identities": ["FAILED x"],
        }
    )
    comments: list[dict[str, object]] = [
        {"created_at": "2026-01-01T00:00:00Z", "body": f"{payload}\n{''}"},
    ]
    comments[0]["body"] = f"<!-- main-red-repair-claim v1 -->\n{payload}"
    active = parse_github_claim_thread(comments)
    assert active is not None and active.owner == "agent-1"
    comments.append(
        {
            "created_at": "2026-01-01T01:00:00Z",
            "body": "<!-- main-red-repair-release v1 --> owner=agent-1",
        }
    )
    assert parse_github_claim_thread(comments) is None


def test_github_remote_blocks_overlapping_owner(claim_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "both")
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_ISSUE", "4046")
    store: dict[str, list[dict[str, object]]] = {"comments": []}

    def fake_gh(args: list[str]) -> str:
        if args[:2] == ["api", "-X"]:
            store["comments"].append(
                {
                    "id": len(store["comments"]) + 1,
                    "created_at": "t",
                    "body": args[-1].split("=", 1)[-1],
                }
            )
            return "{}"
        if "issues/4046/comments" in args[1]:
            return json.dumps([store["comments"]])
        raise AssertionError(args)

    set_gh_runner(fake_gh)
    red = _red("3" * 40, frozenset({"FAILED tests/gh.py::test_one"}))
    record = ClaimRecord(
        main_sha=red.main_sha,
        identities_key=claim_key(red),
        owner="remote-owner",
        claimed_at_unix=7000.0,
        identities=claim_labels(red),
    )
    store["comments"].append(
        {
            "id": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": record.main_sha,
                    "identities_key": record.identities_key,
                    "owner": record.owner,
                    "claimed_at_unix": record.claimed_at_unix,
                    "identities": list(record.identities),
                }
            ),
        }
    )
    ok, msg = try_claim("local-owner", red=red, now=7001.0, claim_dir=claim_dir)
    assert ok is False
    assert "remote-owner" in msg


def test_github_race_loser_backs_off_after_post(
    claim_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "both")
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_ISSUE", "4046")
    red = _red("3" * 40, frozenset({"FAILED tests/race.py::one"}))
    key = claim_key(red)
    winner_body = "<!-- main-red-repair-claim v1 -->\n" + json.dumps(
        {
            "main_sha": red.main_sha,
            "identities_key": key,
            "owner": "winner",
            "claimed_at_unix": 8000.0,
            "identities": list(claim_labels(red)),
        }
    )
    inject_on_post = [
        {
            "id": 10,
            "created_at": "2026-01-01T00:00:00Z",
            "body": winner_body,
        }
    ]
    reset_gh_executable_cache()
    set_gh_runner(None)
    replay = install_main_red_repair_gh_replay(monkeypatch, tmp_path, seed_comments=[], inject_on_post=inject_on_post)
    ok, msg = try_claim("loser", red=red, now=8001.0, claim_dir=claim_dir)
    assert ok is False
    assert "winner" in msg
    claim_file, _ = claim_file_paths(claim_dir)
    assert not claim_file.exists()
    assert any(
        GITHUB_RELEASE_MARKER in str(c.get("body")) and "owner=loser" in str(c.get("body")) for c in replay.comments
    )
    assert any(len(inv) >= 3 and inv[1:3] == ["api", "-X"] for inv in replay.invocations)


def test_release_clears_remote_when_local_belongs_to_other_owner(
    claim_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two hosts: local claim file from host A, remote GitHub claim for owner B on host B."""
    red_local = _red("8" * 40, frozenset({"FAILED tests/local.py::one"}))
    red_remote = _red("8" * 40, frozenset({"FAILED tests/remote.py::two"}))
    try_claim("owner-a", red=red_local, now=10000.0, claim_dir=claim_dir)
    claim_file, _ = claim_file_paths(claim_dir)  # noqa: RUF059 -- preserve the moved test verbatim
    assert {c.owner for c in load_file_claims(claim_dir)} == {"owner-a"}

    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "both")
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_ISSUE", "4046")

    store: dict[str, list[dict[str, object]]] = {"comments": []}
    remote_claimed_at = time.time()
    store["comments"].append(
        {
            "id": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": red_remote.main_sha,
                    "identities_key": claim_key(red_remote),
                    "owner": "owner-b",
                    "claimed_at_unix": remote_claimed_at,
                    "identities": list(claim_labels(red_remote)),
                }
            ),
        }
    )

    def fake_gh(args: list[str]) -> str:
        if args[:2] == ["api", "-X"]:
            store["comments"].append(
                {
                    "id": len(store["comments"]) + 1,
                    "created_at": "2026-01-01T01:00:00Z",
                    "body": args[-1].split("=", 1)[-1],
                }
            )
            return "{}"
        if "issues/4046/comments" in args[1]:
            return json.dumps([store["comments"]])
        raise AssertionError(args)

    set_gh_runner(fake_gh)
    ok, msg = release("owner-b", claim_dir=claim_dir)
    assert ok is True
    assert "released" in msg
    assert "owner-a" in msg
    assert "unchanged" in msg
    assert {c.owner for c in load_file_claims(claim_dir)} == {"owner-a"}
    assert any(
        GITHUB_RELEASE_MARKER in str(c.get("body")) and "owner=owner-b" in str(c.get("body")) for c in store["comments"]
    )


def test_release_clears_remote_without_local_file(claim_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "both")
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_ISSUE", "4046")
    store: dict[str, list[dict[str, object]]] = {"comments": []}
    red = _red("4" * 40, frozenset({"FAILED tests/rel.py::one"}))
    claimed_at = time.time()
    record = ClaimRecord(
        main_sha=red.main_sha,
        identities_key=claim_key(red),
        owner="remote-only",
        claimed_at_unix=claimed_at,
        identities=claim_labels(red),
    )
    store["comments"].append(
        {
            "id": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": record.main_sha,
                    "identities_key": record.identities_key,
                    "owner": record.owner,
                    "claimed_at_unix": record.claimed_at_unix,
                    "identities": list(record.identities),
                }
            ),
        }
    )

    def fake_gh(args: list[str]) -> str:
        if args[:2] == ["api", "-X"]:
            store["comments"].append(
                {
                    "id": len(store["comments"]) + 1,
                    "created_at": "2026-01-01T01:00:00Z",
                    "body": args[-1].split("=", 1)[-1],
                }
            )
            return "{}"
        if "issues/4046/comments" in args[1]:
            return json.dumps([store["comments"]])
        raise AssertionError(args)

    set_gh_runner(fake_gh)
    ok, msg = release("remote-only", claim_dir=claim_dir)
    assert ok is True
    assert "released" in msg
    assert any(GITHUB_RELEASE_MARKER in str(c.get("body")) for c in store["comments"])


def test_parse_github_active_claims_keeps_disjoint_owners() -> None:
    comments = [
        {
            "id": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": "a" * 40,
                    "identities_key": "key-a",
                    "owner": "owner-a",
                    "claimed_at_unix": 1.0,
                    "identities": ["id:FAILED a"],
                }
            ),
        },
        {
            "id": 2,
            "created_at": "2026-01-01T00:01:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": "a" * 40,
                    "identities_key": "key-b",
                    "owner": "owner-b",
                    "claimed_at_unix": 2.0,
                    "identities": ["id:FAILED b"],
                }
            ),
        },
    ]
    active = parse_github_active_claims(comments)
    owners = {record.owner for _cid, record in active}
    assert owners == {"owner-a", "owner-b"}


def test_parse_github_active_claims_keeps_disjoint_same_owner() -> None:
    comments = [
        {
            "id": 1,
            "created_at": "2026-01-01T00:00:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": "a" * 40,
                    "identities_key": "key-a",
                    "owner": "owner-a",
                    "claimed_at_unix": 1.0,
                    "identities": ["id:FAILED a"],
                }
            ),
        },
        {
            "id": 2,
            "created_at": "2026-01-01T00:01:00Z",
            "body": "<!-- main-red-repair-claim v1 -->\n"
            + json.dumps(
                {
                    "main_sha": "a" * 40,
                    "identities_key": "key-b",
                    "owner": "owner-a",
                    "claimed_at_unix": 2.0,
                    "identities": ["id:FAILED b"],
                }
            ),
        },
    ]
    active = parse_github_active_claims(comments)
    keys = {record.identities_key for _cid, record in active}
    assert keys == {"key-a", "key-b"}


def test_third_owner_blocked_by_disjoint_remote_claim(claim_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "both")
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_ISSUE", "4046")
    red_a = _red("5" * 40, frozenset({"FAILED tests/a.py::one"}))
    red_b = _red("5" * 40, frozenset({"FAILED tests/b.py::two"}))
    store: dict[str, list[dict[str, object]]] = {"comments": []}
    for owner, red in (("owner-a", red_a), ("owner-b", red_b)):
        store["comments"].append(
            {
                "id": len(store["comments"]) + 1,
                "created_at": f"2026-01-01T00:0{len(store['comments'])}:00Z",
                "body": "<!-- main-red-repair-claim v1 -->\n"
                + json.dumps(
                    {
                        "main_sha": red.main_sha,
                        "identities_key": claim_key(red),
                        "owner": owner,
                        "claimed_at_unix": 9000.0,
                        "identities": list(claim_labels(red)),
                    }
                ),
            }
        )

    def fake_gh(args: list[str]) -> str:
        if "issues/4046/comments" in args[1]:
            return json.dumps([store["comments"]])
        raise AssertionError(args)

    set_gh_runner(fake_gh)
    ok, msg = try_claim("owner-c", red=red_b, now=9001.0, claim_dir=claim_dir)
    assert ok is False
    assert "owner-b" in msg


def test_github_mode_fails_closed_when_issue_unavailable(claim_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "github")
    monkeypatch.delenv("OPENDJ_MAIN_RED_REPAIR_ISSUE", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def failing_gh(_args: list[str]) -> str:
        raise OSError("network down")

    set_gh_runner(failing_gh)
    red = _red("6" * 40, frozenset({"FAILED tests/fail.py::closed"}))
    with pytest.raises(GithubCoordinationError):
        try_claim("agent", red=red, now=100.0, claim_dir=claim_dir)
