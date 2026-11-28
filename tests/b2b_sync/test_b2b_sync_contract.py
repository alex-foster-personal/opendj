"""The b2b_sync contract (ADR-NEW-module-contracts): Protocols the Link clock reads."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from apps.b2b_sync import contract, link_relay, link_roles
from apps.b2b_sync.contract import LinkRelayPeers, LinkRoleAuthority
from apps.b2b_sync.http import new_role_authority

_REPO = Path(__file__).resolve().parents[2]


def _apps_modules_after_import(module: str) -> set[str]:
    code = f"import sys, {module}; print('\\n'.join(m for m in sys.modules if m.startswith('apps')))"
    out = subprocess.run([sys.executable, "-c", code], cwd=_REPO, capture_output=True, text=True, check=True)
    return set(out.stdout.split())


def test_contract_version() -> None:
    assert contract.CONTRACT_VERSION == "b2b_sync/1", "the b2b_sync contract version changed"


def test_role_authority_satisfies_the_protocol() -> None:
    authority = new_role_authority("e1")
    assert isinstance(authority, LinkRoleAuthority), "RoleAuthority no longer satisfies LinkRoleAuthority"
    snap = authority.snapshot()
    assert {"role", "took_seq", "reason", "engine_id"} <= snap.keys(), f"snapshot lost a key: {sorted(snap)}"
    assert authority.lane_lead(now_s=0.0)[0] in ("self", "peer"), "lane_lead left the LaneLead values"


def test_link_relay_satisfies_the_peers_protocol() -> None:
    assert issubclass(link_relay.LinkRelay, LinkRelayPeers), "LinkRelay no longer satisfies LinkRelayPeers"


def test_lane_lead_and_link_role_have_one_definition() -> None:
    assert link_roles.LaneLead is contract.LaneLead, "LaneLead is defined twice"
    assert link_roles.LinkRole is contract.LinkRole, "LinkRole is defined twice"


def test_contract_imports_no_implementation() -> None:
    loaded = _apps_modules_after_import("apps.b2b_sync.contract")
    assert loaded <= {"apps", "apps.b2b_sync", "apps.b2b_sync.contract"}, f"contract pulled in {sorted(loaded)}"


def test_http_does_not_pull_link_or_transport() -> None:
    loaded = _apps_modules_after_import("apps.b2b_sync.http")
    leaked = {
        m for m in loaded if m.startswith(("apps.ableton_link", "apps.b2b_transport", "apps.b2b_sync.link_relay"))
    }
    assert not leaked, f"apps.b2b_sync.http pulled in {sorted(leaked)}"
