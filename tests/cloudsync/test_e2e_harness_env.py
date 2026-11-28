"""Credential isolation for the disposable real-process CloudSync fleet.

[if] R2 credentials are inherited [then] fleet env excludes them, [else stop].
"""

from __future__ import annotations

import os
from collections.abc import Callable

import pytest

from apps.shared.state import machine_identity
from apps.sync_hub import hub_deploy
from tests.cloudsync.e2e.harness import _base_env, _hub_env

pytestmark = pytest.mark.requirement("CLOUDSYNC-16738")

R2_CREDENTIAL_KEYS = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
SENTINEL = "CLOUDSYNC_E2E_ENV_TEST_SENTINEL"


@pytest.mark.parametrize("build_env", [_base_env, _hub_env], ids=["base", "hub"])
@pytest.mark.parametrize("credentials_present", [True, False], ids=["inherited", "absent"])
def test_fleet_env_isolates_r2_credentials(
    monkeypatch: pytest.MonkeyPatch,
    build_env: Callable[[], dict[str, str]],
    credentials_present: bool,
) -> None:
    """[if] R2 credentials are inherited [then] fleet env excludes them, [else stop]."""
    for key in R2_CREDENTIAL_KEYS:
        if credentials_present:
            monkeypatch.setenv(key, "dummy-e2e-credential")
        else:
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(SENTINEL, "preserved")
    parent_path = os.environ.get("PATH")

    env = build_env()

    assert all(key not in env for key in R2_CREDENTIAL_KEYS)
    assert env[SENTINEL] == "preserved"
    if parent_path is not None:
        assert env["PATH"] == parent_path
    for key, value in hub_deploy.HUB_ENV.items():
        assert env[key] == value
    if build_env is _hub_env:
        assert env[machine_identity.IS_HUB_ENV] == "1"

    env[SENTINEL] = "changed-in-copy"
    env[R2_CREDENTIAL_KEYS[0]] = "changed-in-copy"
    fresh_env = build_env()
    assert fresh_env[SENTINEL] == "preserved"
    assert all(key not in fresh_env for key in R2_CREDENTIAL_KEYS)
    assert os.environ[SENTINEL] == "preserved"
    for key in R2_CREDENTIAL_KEYS:
        if credentials_present:
            assert os.environ[key] == "dummy-e2e-credential"
        else:
            assert key not in os.environ
