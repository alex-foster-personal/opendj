"""``scripts.ci_main_red_repair_claim`` serializes main-red repair work (X26).

Regression lines:
  - if two owners can claim the same main-red set concurrently then broken
  - if main is green and try succeeds then broken
  - if release clears only the matching owner then broken
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ci_main_red import MainRed
from scripts.ci_main_red_repair_claim import (
    EXIT_ERROR,
    claim_file_paths,
    claim_key,
    identities_key,
    main,
    release,
    reset_cli_claim_dir,
    try_claim,
)
from scripts.ci_main_red_repair_claim_file import load_file_claims
from scripts.ci_main_red_repair_claim_github import coord_mode
from tests.scripts.main_red_repair_claim_support import _red


def test_try_claim_blocks_a_second_owner(claim_dir: Path) -> None:
    red = _red("a" * 40, frozenset({"FAILED tests/x.py::test_one"}))
    ok1, _ = try_claim("owner-a", red=red, now=1000.0, claim_dir=claim_dir)
    ok2, msg2 = try_claim("owner-b", red=red, now=1001.0, claim_dir=claim_dir)
    assert ok1 is True
    assert ok2 is False
    assert "owner-a" in msg2


def test_green_main_refuses_claim(claim_dir: Path) -> None:
    red = _red("b" * 40, frozenset())
    ok, msg = try_claim("owner-a", red=red, claim_dir=claim_dir)
    assert ok is False
    assert "not red" in msg


def test_release_only_for_the_holder(claim_dir: Path) -> None:
    red = _red("c" * 40, frozenset({"FAILED tests/y.py::test_two"}))
    try_claim("owner-a", red=red, now=2000.0, claim_dir=claim_dir)
    ok_wrong, _ = release("owner-b", claim_dir=claim_dir)
    assert ok_wrong is False
    ok_right, _ = release("owner-a", claim_dir=claim_dir)
    assert ok_right is True
    claim_file, _ = claim_file_paths(claim_dir)
    assert not claim_file.exists()


def test_identities_key_is_stable() -> None:
    ids = frozenset({"FAILED b", "FAILED a"})
    assert identities_key(ids) == identities_key(frozenset({"FAILED a", "FAILED b"}))


def test_unreadable_job_only_main_is_red_and_claimable(claim_dir: Path) -> None:
    red = MainRed(
        identities=frozenset(),
        failed_job_names=frozenset(),
        main_sha="d" * 40,
        unreadable_job_names=frozenset({"Bundle budgets (per-surface gzip ceilings)"}),
        measured_sha="d" * 40,
    )
    ok, msg = try_claim("owner-a", red=red, now=3000.0, claim_dir=claim_dir)
    assert ok is True
    assert "claimed" in msg
    ok2, _ = try_claim("owner-b", red=red, now=3001.0, claim_dir=claim_dir)
    assert ok2 is False


def test_second_owner_blocked_when_unreadable_job_becomes_readable(claim_dir: Path) -> None:
    job = "Bundle budgets (per-surface gzip ceilings)"
    red_unreadable = MainRed(
        identities=frozenset(),
        failed_job_names=frozenset(),
        unreadable_job_names=frozenset({job}),
        main_sha="7" * 40,
        measured_sha="7" * 40,
    )
    red_readable = MainRed(
        identities=frozenset({"FAILED tests/foo.py::bar"}),
        failed_job_names=frozenset({job}),
        unreadable_job_names=frozenset(),
        main_sha="7" * 40,
        measured_sha="7" * 40,
    )
    try_claim("owner-a", red=red_unreadable, now=10000.0, claim_dir=claim_dir)
    ok, msg = try_claim("owner-b", red=red_readable, now=10001.0, claim_dir=claim_dir)
    assert ok is False
    assert "owner-a" in msg


def test_failed_job_names_without_identities_share_claim_key(claim_dir: Path) -> None:
    red = MainRed(
        identities=frozenset(),
        failed_job_names=frozenset({"quality-ratchet"}),
        main_sha="e" * 40,
        measured_sha="e" * 40,
    )
    assert claim_key(red) == claim_key(red)
    ok, _ = try_claim("owner-a", red=red, now=4000.0, claim_dir=claim_dir)
    assert ok is True


def test_main_returns_exit_error_not_exit_held_on_corrupt_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    corrupt = tmp_path / "main-red.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    monkeypatch.setattr("scripts.ci_main_red_repair_claim_config.MAIN_RED_CACHE", corrupt)
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "file")
    reset_cli_claim_dir()
    assert main(["try", "--owner", "agent"]) == EXIT_ERROR


def test_claim_key_includes_identities_and_unreadable_jobs() -> None:
    red = MainRed(
        identities=frozenset({"FAILED tests/a.py::t"}),
        failed_job_names=frozenset(),
        unreadable_job_names=frozenset({"Bundle budgets (per-surface gzip ceilings)"}),
        main_sha="x" * 40,
        measured_sha="x" * 40,
    )
    key = claim_key(red)
    red_jobs_only = MainRed(
        identities=frozenset(),
        failed_job_names=frozenset(),
        unreadable_job_names=frozenset({"Bundle budgets (per-surface gzip ceilings)"}),
        main_sha="x" * 40,
        measured_sha="x" * 40,
    )
    assert key != claim_key(red_jobs_only)


def test_coord_mode_auto_uses_github_when_gh_token_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "auto")
    monkeypatch.setenv("GH_TOKEN", "test-token")
    assert coord_mode() == "both"


def test_unknown_coord_mode_exits_error(
    claim_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENDJ_MAIN_RED_REPAIR_COORD", "not-a-mode")
    reset_cli_claim_dir()
    code = main(["status"])
    assert code == EXIT_ERROR
    err = capsys.readouterr().err
    assert "not-a-mode" in err


def test_same_owner_refreshes_claim_when_main_advances_but_identity_overlaps(
    claim_dir: Path,
) -> None:
    identity = "FAILED tests/z.py::test_three"
    red_v1 = _red("f" * 40, frozenset({identity}))
    red_v2 = _red("0" * 40, frozenset({identity}))
    try_claim("owner-a", red=red_v1, now=5000.0, claim_dir=claim_dir)
    ok, msg = try_claim("owner-a", red=red_v2, now=5001.0, claim_dir=claim_dir)
    assert ok is True
    assert "refreshed" in msg
    saved = load_file_claims(claim_dir)
    assert len(saved) == 1 and saved[0].main_sha == "0" * 40


def test_second_owner_blocked_when_main_advances_but_identity_overlaps(claim_dir: Path) -> None:
    identity = "FAILED tests/z.py::test_four"
    red_v1 = _red("1" * 40, frozenset({identity}))
    red_v2 = _red("2" * 40, frozenset({identity}))
    try_claim("owner-a", red=red_v1, now=6000.0, claim_dir=claim_dir)
    ok, msg = try_claim("owner-b", red=red_v2, now=6001.0, claim_dir=claim_dir)
    assert ok is False
    assert "owner-a" in msg


def test_file_mode_disjoint_claims_preserve_other_owners(claim_dir: Path) -> None:
    """[if] A holds X and B claims disjoint Y [then] A's record stays [else stop]."""
    main_sha = "9" * 40
    red_x = _red(main_sha, frozenset({"FAILED tests/x.py::one"}))
    red_y = _red(main_sha, frozenset({"FAILED tests/y.py::two"}))
    ok_a, _ = try_claim("owner-a", red=red_x, now=11000.0, claim_dir=claim_dir)
    ok_b, _ = try_claim("owner-b", red=red_y, now=11001.0, claim_dir=claim_dir)
    assert ok_a is True
    assert ok_b is True
    saved = load_file_claims(claim_dir)
    owners = {record.owner for record in saved}
    assert owners == {"owner-a", "owner-b"}
    ok_c, msg_c = try_claim("owner-c", red=red_x, now=11002.0, claim_dir=claim_dir)
    assert ok_c is False
    assert "owner-a" in msg_c


def test_same_owner_disjoint_claims_preserve_both_failures(claim_dir: Path) -> None:
    """[if] owner holds X then claims disjoint Y [then] X stays live [else stop]."""
    main_sha = "8" * 40
    red_x = _red(main_sha, frozenset({"FAILED tests/x.py::one"}))
    red_y = _red(main_sha, frozenset({"FAILED tests/y.py::two"}))
    ok_x, _ = try_claim("owner-a", red=red_x, now=12000.0, claim_dir=claim_dir)
    ok_y, _ = try_claim("owner-a", red=red_y, now=12001.0, claim_dir=claim_dir)
    assert ok_x is True
    assert ok_y is True
    saved = load_file_claims(claim_dir)
    keys = {record.identities_key for record in saved}
    assert keys == {claim_key(red_x), claim_key(red_y)}
    ok_c, msg_c = try_claim("owner-b", red=red_x, now=12002.0, claim_dir=claim_dir)
    assert ok_c is False
    assert "owner-a" in msg_c


def test_module_imports_without_fcntl_directly() -> None:
    source = Path("scripts/ci_main_red_repair_claim.py").read_text(encoding="utf-8")
    assert "import fcntl" not in source
