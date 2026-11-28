"""NATIVE-08: user-facing servers refuse to start with the madmom bench flag set."""

from __future__ import annotations

import pytest

from apps.analysis.backends import NONSHIPPABLE_ENV as BACKENDS_ENV
from apps.shared.nonshippable_guard import (
    DEV_ENV,
    NONSHIPPABLE_ENV,
    PYTEST_ENV,
    NonshippableFlagInService,
    refuse_nonshippable_flag,
)


def test_flag_set_in_production_refuses() -> None:
    with pytest.raises(NonshippableFlagInService, match="CC BY-NC-SA"):
        refuse_nonshippable_flag("svc", {NONSHIPPABLE_ENV: "1"})


@pytest.mark.parametrize("extra", [{PYTEST_ENV: "t::x (call)"}, {DEV_ENV: "1"}])
def test_flag_allowed_in_dev_or_test(extra: dict[str, str]) -> None:
    refuse_nonshippable_flag("svc", {NONSHIPPABLE_ENV: "1", **extra})


def test_flag_unset_starts() -> None:
    refuse_nonshippable_flag("svc", {})


def test_backend_registry_uses_the_same_flag() -> None:
    assert BACKENDS_ENV == NONSHIPPABLE_ENV


def _production_env_with_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(NONSHIPPABLE_ENV, "1")
    monkeypatch.delenv(PYTEST_ENV, raising=False)
    monkeypatch.delenv(DEV_ENV, raising=False)


def test_webui_server_refuses_to_assemble(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.webui.server.app import create_app

    _production_env_with_flag(monkeypatch)
    with pytest.raises(NonshippableFlagInService, match="webui server"):
        create_app()
