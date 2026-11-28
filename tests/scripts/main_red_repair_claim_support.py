"""Shared helpers for main-red repair claim tests."""

from __future__ import annotations

from scripts.ci_main_red import MainRed


def _red(main_sha: str, identities: frozenset[str]) -> MainRed:
    return MainRed(
        identities=identities,
        failed_job_names=frozenset(),
        main_sha=main_sha,
        measured_sha=main_sha,
    )
