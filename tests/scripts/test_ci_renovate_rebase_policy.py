"""Renovate rebases a branch only when it conflicts, never because main moved.

CICD-SPEED L02 (private-path-redacted; ADR-NEW-renovate-rebases-only-on-conflict).
A rebase onto a newer main therefore buys no protection, but each one is a new
PR head that pays a full `ci.yml` + `e2e.yml` run and cancels the previous one.

Measured Tue 6 Oct 17:00Z to Wed 7 Oct 17:00Z: `renovate/npm-sharp-vulnerability` (a
devDependency patch, so the automerge rule matched and Renovate's `auto` resolved to
`behind-base-branch`) got 31 PR heads carrying one identical patch (git patch-id), 1,663
runner-minutes, 564 of them in cancelled runs.

Single-line intent:
  - [if] rebaseWhen is not `conflicted` [then] automerge PRs rebase on main moves, [else stop].
  - [if] a rule or preset restores `behind-base-branch` [then] its churn returns, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.requirement("INFRA-03")

ROOT = Path(__file__).resolve().parents[2]
RENOVATE = ROOT / "renovate.json"

# Values of Renovate's `rebaseWhen` that rebase a branch merely because the base moved:
# `behind-base-branch` directly, `auto` whenever the branch automerges (Renovate
# `workers/repository/update/branch/reuse.js`, determineRebaseWhenValue).
_REBASES_ON_BASE_MOVE = frozenset({"behind-base-branch", "auto"})
# Presets that set rebaseWhen=behind-base-branch (Renovate `config/presets/internal/default.js`).
_REBASE_STALE_PRESETS = frozenset({":rebaseStalePrs", "default:rebaseStalePrs"})


def _config() -> dict[str, Any]:
    return json.loads(RENOVATE.read_text(encoding="utf-8"))


def _nested_rebase_settings(node: Any, path: str = "$") -> list[tuple[str, Any]]:
    """Nested `rebaseWhen` and every `keepUpdatedLabel`, with their JSON paths."""
    found: list[tuple[str, Any]] = []
    if isinstance(node, dict):
        for key, value in node.items():
            child = f"{path}.{key}"
            if key == "keepUpdatedLabel" or (key == "rebaseWhen" and path != "$"):
                found.append((child, value))
            found.extend(_nested_rebase_settings(value, child))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_nested_rebase_settings(value, f"{path}[{index}]"))
    return found


def _base_move_offenders(config: dict[str, Any]) -> list[tuple[str, Any]]:
    """Settings that restore base-movement rebases, including root labels."""
    return [
        (path, value)
        for path, value in _nested_rebase_settings(config)
        if path.endswith(".keepUpdatedLabel") or value in _REBASES_ON_BASE_MOVE
    ]


def _extends_presets(node: Any) -> list[str]:
    """Every preset named in any `extends` list, at the top level or nested in a rule."""
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "extends" and isinstance(value, list):
                found.extend(item for item in value if isinstance(item, str))
            found.extend(_extends_presets(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_extends_presets(value))
    return found


def test_renovate_rebases_only_on_conflict() -> None:
    """[if] rebaseWhen isn't `conflicted` [then] automerge PRs rebase as main moves, [else stop]."""
    assert _config().get("rebaseWhen") == "conflicted"


def test_no_rule_or_preset_brings_base_move_rebases_back() -> None:
    """[if] a rule or preset restores `behind-base-branch` [then] its churn returns, [else stop].

    The top-level value is inherited by every packageRule, lockFileMaintenance and
    vulnerabilityAlerts, so this test reads every nested override. A `keepUpdatedLabel`
    is the per-PR way to force `behind-base-branch`, so it counts too.
    """
    config = _config()
    offenders = _base_move_offenders(config)
    assert offenders == [], offenders
    assert "keepUpdatedLabel" not in config, "a top-level keepUpdatedLabel forces behind-base-branch"
    assert _REBASE_STALE_PRESETS.isdisjoint(_extends_presets(config))
    # The instrument must be able to see a nested override at all (positive control).
    probe = {"packageRules": [{"rebaseWhen": "behind-base-branch"}]}
    expected = [("$.packageRules[0].rebaseWhen", "behind-base-branch")]
    assert _base_move_offenders(probe) == expected
    # Root labels must reach the same offender check; the valid root policy must not.
    root_probe = {"rebaseWhen": "conflicted", "keepUpdatedLabel": "keep-updated"}
    assert _base_move_offenders(root_probe) == [("$.keepUpdatedLabel", "keep-updated")]
    assert _base_move_offenders({"rebaseWhen": "conflicted"}) == []


def test_existing_renovate_branches_update_only_inside_the_schedule() -> None:
    """S2 round 8, Tue 3 Nov 2026: `schedule` alone stops new branches only; with the default
    `updateNotScheduled: true` Renovate pushed `renovate/pip_requirements-non-major` 20 times
    between 06:43Z and 14:57Z on a Tuesday, and 22 of 31 PR CI runs on Renovate branches that
    day were cancelled by the next push.
    [if] updateNotScheduled is not false [then] out-of-schedule pushes come back, [else stop].
    [if] vulnerability alerts lose `at any time` [then] security fixes wait a week, [else stop]."""
    config = _config()
    assert config["updateNotScheduled"] is False
    assert config["vulnerabilityAlerts"]["schedule"] == ["at any time"]


@pytest.mark.parametrize("preset", [":rebaseStalePrs", "default:rebaseStalePrs"])
def test_stale_rebase_presets_are_found_in_nested_extends(preset: str) -> None:
    """[if] a packageRule extends a stale-rebase preset [then] the scan reports it, [else stop]."""
    probe = {"extends": ["config:recommended"], "packageRules": [{"extends": [preset]}]}
    assert not _REBASE_STALE_PRESETS.isdisjoint(_extends_presets(probe))
    assert _REBASE_STALE_PRESETS.isdisjoint(_extends_presets({"extends": ["config:recommended"]}))
