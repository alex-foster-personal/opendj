"""Every public name on apps.sync_hub.client stays on the facade after splits."""

from __future__ import annotations

import importlib

import pytest

from apps.sync_hub import client, client_constants


@pytest.mark.parametrize("name", client.__all__)
def test_all_exports_importable(name: str) -> None:
    """[if] name is in client.__all__ [then] getattr(client, name) succeeds, [else stop]."""
    getattr(client, name)


def test_batch_constants_match_constants_module() -> None:
    """[if] client re-exports limits [then] they equal client_constants, [else stop]."""
    assert client.PUSH_BATCH_ROWS == client_constants.PUSH_BATCH_ROWS
    assert client.PULL_LIMIT == client_constants.PULL_LIMIT
    assert client.MAX_ROUNDS == client_constants.MAX_ROUNDS


def test_digests_callable_from_facade() -> None:
    """[if] tests use client._digests [then] the facade exposes it, [else stop]."""
    assert callable(client._digests)


def test_reload_preserves_export_set() -> None:
    """[if] client is reloaded [then] __all__ is unchanged, [else stop]."""
    expected = tuple(client.__all__)
    importlib.reload(client)
    assert tuple(client.__all__) == expected
