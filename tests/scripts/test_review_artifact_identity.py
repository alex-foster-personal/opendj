"""Direct tests for scripts.review_identity (shared Claude/Sol predicates).

Wrapper modules pin lane integration; this file pins the shared helper those
wrappers delegate to, including parity between wrapper and is_lane_* calls.
"""

from __future__ import annotations

import pytest

from scripts.review_claude import (
    CLAUDE_LOGINS,
    CLAUDE_MARKER,
    is_claude_artifact,
    is_claude_thread,
)
from scripts.review_claude import (
    marker as claude_marker,
)
from scripts.review_identity import is_lane_artifact, is_lane_thread, normalize_login
from scripts.review_sol import (
    SOL_LOGINS,
    SOL_MARKER,
    is_sol_artifact,
    is_sol_thread,
)
from scripts.review_sol import (
    marker as sol_marker,
)

HEAD = "6e7051ea7cbb0d4dbb84a3f43e0f9ee0d0aa1ba1"
OLD = "0f1e2d3c4b5a69788796a5b4c3d2e1f009182736"
MAINTAINER = "maintainer"
CLAUDE_MARK = claude_marker(HEAD, "claude-opus-5")
SOL_MARK = sol_marker(HEAD, "local", "gpt-5.6-sol")


# ----- normalize_login ------------------------------------------------------


def test_normalize_login_strips_bot_suffix_and_lowercases() -> None:
    assert normalize_login("User[bot]") == "user"
    assert normalize_login("User") == "user"
    assert normalize_login("maintainer") == "maintainer"


# ----- is_lane_artifact (direct) --------------------------------------------


def test_lane_artifact_trusted_login_and_marker_at_head() -> None:
    body = f"review\n{CLAUDE_MARK}"
    assert is_lane_artifact(MAINTAINER, body, HEAD, CLAUDE_LOGINS, CLAUDE_MARKER) is True


def test_lane_artifact_untrusted_login_with_marker() -> None:
    assert is_lane_artifact("some-drive-by", f"x\n{CLAUDE_MARK}", HEAD, CLAUDE_LOGINS, CLAUDE_MARKER) is False


def test_lane_artifact_trusted_login_without_marker() -> None:
    assert is_lane_artifact(MAINTAINER, "LGTM", HEAD, CLAUDE_LOGINS, CLAUDE_MARKER) is False


def test_lane_artifact_stale_sha_in_marker() -> None:
    stale = claude_marker(OLD, "claude-opus-5")
    assert is_lane_artifact(MAINTAINER, stale, HEAD, CLAUDE_LOGINS, CLAUDE_MARKER) is False


def test_lane_artifact_abbreviated_sha_in_marker() -> None:
    short = claude_marker(HEAD[:7], "claude-opus-5")
    assert is_lane_artifact(MAINTAINER, short, HEAD, CLAUDE_LOGINS, CLAUDE_MARKER) is True


def test_lane_artifact_malformed_marker() -> None:
    assert (
        is_lane_artifact(
            MAINTAINER,
            f"<!-- claude-review sha={HEAD} -->",
            HEAD,
            CLAUDE_LOGINS,
            CLAUDE_MARKER,
        )
        is False
    )


@pytest.mark.parametrize("body", ["", None])
def test_lane_artifact_falsey_body_treated_as_empty(body: str | None) -> None:
    assert (
        is_lane_artifact(MAINTAINER, body, HEAD, CLAUDE_LOGINS, CLAUDE_MARKER)  # type: ignore[arg-type]
        is False
    )


# ----- is_lane_thread (direct) ----------------------------------------------


def test_lane_thread_trusted_login_with_marker_any_head() -> None:
    body = claude_marker(OLD, "claude-opus-5")
    assert is_lane_thread(MAINTAINER, body, CLAUDE_LOGINS, CLAUDE_MARKER) is True


def test_lane_thread_trusted_login_without_marker() -> None:
    assert is_lane_thread(MAINTAINER, "plain comment", CLAUDE_LOGINS, CLAUDE_MARKER) is False


def test_lane_thread_untrusted_login_with_marker() -> None:
    assert is_lane_thread("some-drive-by", CLAUDE_MARK, CLAUDE_LOGINS, CLAUDE_MARKER) is False


# ----- wrapper parity -------------------------------------------------------


@pytest.mark.parametrize(
    "login,body,head_sha",
    [
        (MAINTAINER, f"Claude review\n{CLAUDE_MARK}", HEAD),
        (MAINTAINER, "LGTM", HEAD),
        ("some-drive-by", f"x\n{CLAUDE_MARK}", HEAD),
        (MAINTAINER, claude_marker(OLD, "claude-opus-5"), HEAD),
        (MAINTAINER, f"Sol review\n{SOL_MARK}", HEAD),
        ("some-drive-by", f"x\n{SOL_MARK}", HEAD),
    ],
)
def test_wrappers_match_lane_artifact(login: str, body: str, head_sha: str) -> None:
    assert is_claude_artifact(login, body, head_sha) == is_lane_artifact(
        login, body, head_sha, CLAUDE_LOGINS, CLAUDE_MARKER
    )
    assert is_sol_artifact(login, body, head_sha) == is_lane_artifact(login, body, head_sha, SOL_LOGINS, SOL_MARKER)


@pytest.mark.parametrize(
    "login,body",
    [
        (MAINTAINER, claude_marker(OLD, "claude-opus-5")),
        (MAINTAINER, "plain"),
        ("some-drive-by", CLAUDE_MARK),
        (MAINTAINER, sol_marker(OLD, "local", "gpt-5.6-sol")),
        ("some-drive-by", SOL_MARK),
    ],
)
def test_wrappers_match_lane_thread(login: str, body: str) -> None:
    assert is_claude_thread(login, body) == is_lane_thread(login, body, CLAUDE_LOGINS, CLAUDE_MARKER)
    assert is_sol_thread(login, body) == is_lane_thread(login, body, SOL_LOGINS, SOL_MARKER)
