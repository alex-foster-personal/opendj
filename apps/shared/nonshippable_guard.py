"""Refuse to start a service while the non-shippable bench flag is set (NATIVE-08).

``MDT_BENCH_NONSHIPPABLE=1`` lets ``apps.analysis.backends.get_backend`` resolve
``librosa+madmom``, whose pretrained models are CC BY-NC-SA 4.0 (non-commercial).
That flag is for bench and CI jobs only. A server that serves users, paid or not,
must never run with it, so each server's app factory calls
:func:`refuse_nonshippable_flag` first and fails at startup instead of at the
first analysis job.

Dev and test are the only places the flag may coexist with a server:

* test: pytest sets ``PYTEST_CURRENT_TEST`` while a test runs;
* dev: the operator sets ``OPENDJ_DEV=1`` explicitly. No default infers it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

#: The bench flag itself, re-exported by ``apps.analysis.backends``.
NONSHIPPABLE_ENV: str = "MDT_BENCH_NONSHIPPABLE"
#: Explicit opt-in that marks a developer's own process.
DEV_ENV: str = "OPENDJ_DEV"
#: Set by pytest for the duration of each test.
PYTEST_ENV: str = "PYTEST_CURRENT_TEST"


class NonshippableFlagInService(RuntimeError):
    """A user-facing server was started with the non-shippable bench flag set."""


def refuse_nonshippable_flag(service: str, environ: Mapping[str, str] | None = None) -> None:
    """Raise :class:`NonshippableFlagInService` if the bench flag is set outside dev or test."""
    env = os.environ if environ is None else environ
    if not env.get(NONSHIPPABLE_ENV):
        return
    if env.get(PYTEST_ENV) or env.get(DEV_ENV) == "1":
        return
    raise NonshippableFlagInService(
        f"{service} refuses to start: {NONSHIPPABLE_ENV} is set, which enables "
        "madmom's CC BY-NC-SA 4.0 (non-commercial) models. It is for bench and CI "
        f"jobs only (NATIVE-08). Unset it, or set {DEV_ENV}=1 on a developer machine."
    )


__all__ = [
    "DEV_ENV",
    "NONSHIPPABLE_ENV",
    "PYTEST_ENV",
    "NonshippableFlagInService",
    "refuse_nonshippable_flag",
]
