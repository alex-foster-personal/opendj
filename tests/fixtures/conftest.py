"""Pytest helpers scoped to ``tests/fixtures/``.

Exposes:

* :func:`requires_fixture` - a decorator that skips the wrapped test if
  a named fixture isn't resolvable on the current machine. For OPTIONAL,
  dev-machine-only fixtures (e.g. ``rb-usb-export-big``) where a missing
  external host must never break the suite.
* :func:`resolve_required_fixture` - resolves a REQUIRED acceptance
  fixture. When ``MUX_FIXTURE_HOST`` is unset and the default external
  fixture host is not mounted, resolution skips with a static
  ``UNAVAILABLE`` reason. Otherwise it fails closed unless the caller
  opts out via ``MDT_ALLOW_MISSING_FIXTURES=1``. An explicit missing
  ``MUX_FIXTURE_HOST``, a missing subpath on a mounted host, and
  contract mismatch still fail closed. For fixtures backing named
  requirement/acceptance tests (CAT-*, GUARD-*), an unavailable
  drive must not read as a green run on CI that promised those fixtures
  (see ADR-0010); hosts without the default drive report skipped, not
  failed.

The sibling ``big_usb_fixture`` pytest fixture lives in the repo-root
``conftest.py`` so that tests anywhere under ``tests/`` can consume it
(pytest conftests only propagate fixtures downward, and tests outside
``tests/fixtures/`` wouldn't see a fixture defined here).
"""
from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn, TypeVar

import pytest

from apps.sync.usb.pioneer.fixture_resolver import (
    FixtureContractMismatch,
    FixtureNotAvailable,
    external_host_available,
    fixture_path,
    verify_fixture_contract,
)

__all__ = ["requires_fixture", "resolve_required_fixture"]

F = TypeVar("F", bound=Callable[..., object])


def requires_fixture(name: str) -> Callable[[F], F]:
    """Skip the decorated test when ``name`` cannot be resolved.

    Use when a single test needs a specific fixture but you don't want
    the whole module to pay the resolver-import cost up front.

    Example
    -------
    >>> @requires_fixture("rb-usb-export-big")
    ... def test_something(): ...

    Implementation note: we resolve eagerly at import time (not at test
    call time) so that pytest's collection phase picks up the skip
    reason and the test is visibly greyed out in the report. This
    matches the stylistic choice in ``private-path-redacted``
    where the module-level ``FIXTURE`` check raises at collection.
    """
    def decorator(fn: F) -> F:
        try:
            fixture_path(name)
        except (FixtureNotAvailable, FileNotFoundError) as exc:
            return pytest.mark.skip(  # type: ignore[return-value]
                reason=f"Fixture {name!r} not available: {exc}"
            )(fn)
        return fn

    return decorator


def _fail_closed_unless_missing_allowed(detail: str) -> NoReturn:
    """Fail unless ``MDT_ALLOW_MISSING_FIXTURES=1`` explicitly opts out.

    Shared by :func:`resolve_required_fixture` and the root ``conftest.py``
    rekordbox fixture (which keeps its own copy with more specific wording,
    since it names the concrete downstream coverage that would be lost).

    :func:`resolve_required_fixture` skips first (with a static ``UNAVAILABLE``
    reason) when ``MUX_FIXTURE_HOST`` is unset and the default external host is
    not mounted; an explicit ``MUX_FIXTURE_HOST``, a missing subpath on a host
    that is present, and contract mismatches still fail closed here or via
    ``pytest.fail``.

    ``allow_module_level=True`` because ``resolve_required_fixture`` is called
    from module-level constants (e.g. ``FIXTURE = resolve_required_fixture(...)``
    in ``test_pioneer_reader.py``), not only from inside test/fixture function
    bodies; plain ``pytest.skip()`` raises ``Failed: ... pass
    allow_module_level=True`` in that context instead of skipping.
    """
    from tests.support.public_clone import PUBLIC_CLONE_REASON, is_public_clone

    if is_public_clone():
        pytest.skip(f"{PUBLIC_CLONE_REASON} {detail}", allow_module_level=True)
    if os.environ.get("MDT_ALLOW_MISSING_FIXTURES") == "1":
        pytest.skip(f"{detail} (MDT_ALLOW_MISSING_FIXTURES=1 set)", allow_module_level=True)
    else:
        pytest.fail(
            f"{detail} Set MDT_ALLOW_MISSING_FIXTURES=1 to explicitly skip "
            "on a machine that knowingly lacks the fixture host; unset, "
            "this fails closed rather than silently dropping acceptance "
            "coverage (AGENTS.md: never silently skip acceptance for "
            "missing data)."
        )
    raise AssertionError("unreachable: pytest.skip/pytest.fail always raise")


def resolve_required_fixture(name: str) -> Path:
    """Resolve a REQUIRED acceptance fixture, failing closed when missing.

    Use for fixtures that back a named requirement/acceptance test
    (``@pytest.mark.requirement("CAT-06")`` etc.) rather than an optional
    dev-machine convenience fixture -- see :func:`requires_fixture` for
    that case. When ``MUX_FIXTURE_HOST`` is unset and the default external
    fixture host is not mounted, resolution raises :class:`FixtureNotAvailable`
    for ``.extern`` markers; this helper turns that into ``pytest.skip`` with a
    static ``UNAVAILABLE`` reason so CI hosts without the drive report skipped,
    not failed. An explicit ``MUX_FIXTURE_HOST`` that is missing, a missing
    subpath on a present host, and :class:`FixtureContractMismatch` still fail
    closed.

    Once resolved, the fixture's complete content is verified against
    ``tests/fixtures/<name>.contract.json`` (see
    :func:`apps.sync.usb.pioneer.fixture_resolver.verify_fixture_contract`) before the
    path is handed back, so a stale or partially copied external host is
    rejected rather than silently used. Contract mismatch is never gated by
    ``MDT_ALLOW_MISSING_FIXTURES`` -- that variable is about an unavailable
    host, not a corrupted or stale one that IS available.
    """
    try:
        root = fixture_path(name)
    except (FixtureNotAvailable, FileNotFoundError) as exc:
        mux = os.environ.get("MUX_FIXTURE_HOST", "").strip()
        if (
            not mux
            and isinstance(exc, FixtureNotAvailable)
            and "External fixture host not mounted" in str(exc)
            and not external_host_available()
        ):
            pytest.skip(
                "UNAVAILABLE: external fixture host is not mounted; mount the drive "
                "or set MUX_FIXTURE_HOST "
                f"(tests/fixtures/{name}.extern)",
                allow_module_level=True,
            )
        _fail_closed_unless_missing_allowed(f"Fixture {name!r} not available: {exc}")
    try:
        verify_fixture_contract(name, root)
    except FixtureContractMismatch as exc:
        pytest.fail(str(exc))
    return root
