"""Update channel apply CLI and engine-relaunch tests."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Any

import httpx
import pytest

from apps.engine_core.update_channel import _apply_via_engine

from tests.engine_core.test_update_channel_support import (
    NEW_ENGINE_PORT,
    OLD_ENGINE_PORT,
    REPO_ROOT,
    RUNNING_SHA_FULL,
    RUNNING_VERSION,
    _bump_patch_version,
)


# ----- the agent-native path ----------------------------------------------
def test_the_cli_exists_and_refuses_an_unreachable_channel() -> None:
    # Agent parity: the same question the UI button asks, over a CLI, and a
    # NON-ZERO exit so a script cannot read an outage as up-to-date.
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.engine_core.update_channel",
            "check",
            "--endpoint",
            "http://127.0.0.1:9/latest.json",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 2, (
        f"expected a non-zero exit on an unreachable channel; stdout={result.stdout} stderr={result.stderr}"
    )
    payload = json.loads(result.stdout)
    assert payload["status"] in {"endpoint-unreachable", "identity-unavailable"}


def _apply_http_handler(calls: dict[str, Any] | None = None):
    state: dict[str, Any] = calls if calls is not None else {"build_info": 0, "apply_status_polls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        announced = state.get("announced_version") or _bump_patch_version(RUNNING_VERSION)
        if request.url.path.endswith("/build-info"):
            state["build_info"] = state.get("build_info", 0) + 1
            first = state["build_info"] == 1
            sha = RUNNING_SHA_FULL if first else "deadbeef0000000000000000000000000000beef"
            return httpx.Response(
                200,
                json={
                    "source": "payload",
                    "engine_version": "0.1.0",
                    "git_sha": sha[:8],
                    "git_sha_full": sha,
                    "git_branch": "main",
                    "git_dirty": False,
                    "built_at_utc": "2026-08-31T12:00:00Z",
                    "built_at_kind": "payload-build",
                    "app_version": (RUNNING_VERSION if first else state.get("after_version") or announced),
                },
            )
        if request.url.path.endswith("/update/check"):
            status = state.get("check_status", "update-available")
            return httpx.Response(200, json={"status": status, "available_version": announced})
        if request.url.path.endswith("/update/apply") and request.method == "POST":
            return httpx.Response(
                202,
                json={
                    "accepted": True,
                    "available_version": announced,
                    "command_id": "abc123",
                },
            )
        if "/update/apply/" in request.url.path:
            state["apply_status_polls"] = state.get("apply_status_polls", 0) + 1
            apply_status = state.get("apply_status", "succeeded")
            if apply_status == "never":
                return httpx.Response(
                    200,
                    json={
                        "command_id": "abc123",
                        "state": "claimed",
                        "outcome": None,
                        "error": None,
                        "enqueued_at_utc": "2026-09-15T08:00:00.000Z",
                        "claimed_at_utc": "2026-09-15T08:00:01.000Z",
                        "completed_at_utc": None,
                    },
                )
            if apply_status == "failed":
                return httpx.Response(
                    200,
                    json={
                        "command_id": "abc123",
                        "state": "failed",
                        "outcome": "refused",
                        "error": "minisign verify failed",
                        "enqueued_at_utc": "2026-09-15T08:00:00.000Z",
                        "claimed_at_utc": "2026-09-15T08:00:01.000Z",
                        "completed_at_utc": "2026-09-15T08:00:02.000Z",
                    },
                )
            if apply_status == "claimed" and state["apply_status_polls"] < 2:
                return httpx.Response(
                    200,
                    json={
                        "command_id": "abc123",
                        "state": "claimed",
                        "outcome": None,
                        "error": None,
                        "enqueued_at_utc": "2026-09-15T08:00:00.000Z",
                        "claimed_at_utc": "2026-09-15T08:00:01.000Z",
                        "completed_at_utc": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "command_id": "abc123",
                    "state": "succeeded",
                    "outcome": "installed",
                    "error": None,
                    "enqueued_at_utc": "2026-09-15T08:00:00.000Z",
                    "claimed_at_utc": "2026-09-15T08:00:01.000Z",
                    "completed_at_utc": "2026-09-15T08:00:02.000Z",
                },
            )
        raise AssertionError(f"unexpected URL {request.url}")

    return handler


def _relaunch_apply_http_handler(*, after_version: str | None = None):
    state = {"apply_status_polls": 0}
    higher_version = after_version or _bump_patch_version(RUNNING_VERSION)

    def old_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/build-info"):
            return httpx.Response(
                200,
                json={
                    "source": "payload",
                    "engine_version": "0.1.0",
                    "git_sha": RUNNING_SHA_FULL[:8],
                    "git_sha_full": RUNNING_SHA_FULL,
                    "git_branch": "main",
                    "git_dirty": False,
                    "built_at_utc": "2026-08-31T12:00:00Z",
                    "built_at_kind": "payload-build",
                    "app_version": RUNNING_VERSION,
                },
            )
        if request.url.path.endswith("/update/check"):
            return httpx.Response(
                200,
                json={"status": "update-available", "available_version": higher_version},
            )
        if request.url.path.endswith("/update/apply") and request.method == "POST":
            return httpx.Response(
                202,
                json={
                    "accepted": True,
                    "available_version": higher_version,
                    "command_id": "abc123",
                },
            )
        if "/update/apply/" in request.url.path:
            state["apply_status_polls"] += 1
            if state["apply_status_polls"] == 1:
                return httpx.Response(
                    200,
                    json={
                        "command_id": "abc123",
                        "state": "claimed",
                        "outcome": None,
                        "error": None,
                        "enqueued_at_utc": "2026-09-15T08:00:00.000Z",
                        "claimed_at_utc": "2026-09-15T08:00:01.000Z",
                        "completed_at_utc": None,
                    },
                )
            raise httpx.ConnectError("connection refused")
        raise AssertionError(f"unexpected OLD URL {request.url}")

    def new_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/build-info"):
            return httpx.Response(
                200,
                json={
                    "source": "payload",
                    "engine_version": "0.1.0",
                    "git_sha": "deadbeef",
                    "git_sha_full": "deadbeef0000000000000000000000000000beef",
                    "git_branch": "main",
                    "git_dirty": False,
                    "built_at_utc": "2026-09-15T10:00:57Z",
                    "built_at_kind": "payload-build",
                    "app_version": higher_version,
                },
            )
        raise AssertionError(f"unexpected NEW URL {request.url}")

    def routing_handler(request: httpx.Request) -> httpx.Response:
        if request.url.port == NEW_ENGINE_PORT:
            return new_handler(request)
        if request.url.port == OLD_ENGINE_PORT:
            return old_handler(request)
        raise AssertionError(f"unexpected port in {request.url}")

    return routing_handler


def _apply_http_handler_status_connect_error_before_claim():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/build-info"):
            return httpx.Response(
                200,
                json={
                    "source": "payload",
                    "engine_version": "0.1.0",
                    "git_sha": RUNNING_SHA_FULL[:8],
                    "git_sha_full": RUNNING_SHA_FULL,
                    "git_branch": "main",
                    "git_dirty": False,
                    "built_at_utc": "2026-08-31T12:00:00Z",
                    "built_at_kind": "payload-build",
                    "app_version": RUNNING_VERSION,
                },
            )
        if request.url.path.endswith("/update/check"):
            return httpx.Response(
                200,
                json={"status": "update-available", "available_version": "0.1.1"},
            )
        if request.url.path.endswith("/update/apply") and request.method == "POST":
            return httpx.Response(
                202,
                json={
                    "accepted": True,
                    "available_version": "0.1.1",
                    "command_id": "abc123",
                },
            )
        if "/update/apply/" in request.url.path:
            raise httpx.ConnectError("connection refused")
        raise AssertionError(f"unexpected URL {request.url}")

    return handler


def _mock_client_factory(module, transport: httpx.MockTransport):
    original = module.httpx.Client

    def client_factory(*args, **kwargs):
        if not args and not kwargs:
            return httpx.Client(transport=transport)
        return original(*args, **kwargs)

    return client_factory


def test_apply_cli_refuses_when_check_is_not_update_available(monkeypatch) -> None:
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_apply_http_handler({"build_info": 0, "check_status": "up-to-date"}))
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    assert _apply_via_engine("http://127.0.0.1:8685", 1.0) == 2


def test_apply_cli_exits_zero_when_build_identity_changes(monkeypatch) -> None:
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_apply_http_handler())
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    monkeypatch.setattr(
        module,
        "resolve_origin",
        lambda *a, **k: type("O", (), {"base_url": "http://127.0.0.1:8685"})(),
    )
    assert _apply_via_engine("http://127.0.0.1:8685", 5.0) == 0


def test_apply_refuses_a_relaunch_that_is_not_the_announced_version(
    monkeypatch,
) -> None:
    """A relaunch onto some OTHER build is not the install that was asked for."""
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_apply_http_handler({"build_info": 0, "after_version": "0.1.2"}))
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    monkeypatch.setattr(
        module,
        "resolve_origin",
        lambda *a, **k: type("O", (), {"base_url": "http://127.0.0.1:8685"})(),
    )
    assert _apply_via_engine("http://127.0.0.1:8685", 2.0) == 3


def test_apply_bounds_the_install_wait(monkeypatch) -> None:
    """A shell that never reports leaves the caller waiting, not hanging.

    The bound is the point: an unbounded wait here hangs the agent that asked
    for the install, which is worse than a non-zero exit it can read.
    """
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_apply_http_handler({"build_info": 0, "apply_status": "never"}))
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    monkeypatch.setattr(module, "APPLY_STATUS_POLL_INTERVAL_S", 0.0)
    started = time.monotonic()
    assert _apply_via_engine("http://127.0.0.1:8685", 1.0) == 3
    assert time.monotonic() - started < 30.0


def test_check_via_engine_exits_nonzero_when_the_engine_answers_nonsense() -> None:
    """A body that is not the check document is a fault, never a quiet pass."""
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))
    with httpx.Client(transport=transport) as client:
        outcome = module.check_via_engine("http://127.0.0.1:8685", client=client)
    assert outcome.status == module.STATUS_ENGINE_MALFORMED
    assert outcome.actionable is False
    assert "8685" in (outcome.detail or "")


def test_apply_cli_exits_3_when_shell_reports_failed(monkeypatch, capsys) -> None:
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_apply_http_handler({"build_info": 0, "apply_status": "failed"}))
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    monkeypatch.setattr(module, "APPLY_STATUS_POLL_INTERVAL_S", 0.0)
    assert _apply_via_engine("http://127.0.0.1:8685", 1.0) == 3
    captured = capsys.readouterr()
    assert '"state": "failed"' in captured.out
    assert "minisign verify failed" in captured.out


def test_apply_cli_exits_zero_after_engine_relaunch(monkeypatch, capsys) -> None:
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_relaunch_apply_http_handler())
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    monkeypatch.setattr(module, "APPLY_STATUS_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        module,
        "resolve_origin",
        lambda *a, **k: type(
            "O",
            (),
            {"base_url": f"http://127.0.0.1:{NEW_ENGINE_PORT}"},
        )(),
    )
    assert _apply_via_engine(f"http://127.0.0.1:{OLD_ENGINE_PORT}", 1.0) == 0
    captured = capsys.readouterr()
    assert '"changed": true' in captured.out
    assert _bump_patch_version(RUNNING_VERSION) in captured.out
    assert "engine relaunch detected" in captured.err


def test_apply_cli_exits_3_when_relaunch_reports_same_version(monkeypatch) -> None:
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_relaunch_apply_http_handler(after_version=RUNNING_VERSION))
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    monkeypatch.setattr(module, "APPLY_STATUS_POLL_INTERVAL_S", 0.0)
    monkeypatch.setattr(module, "RELAUNCH_BUILD_INFO_TIMEOUT_S", 0.01)
    monkeypatch.setattr(module.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        module,
        "resolve_origin",
        lambda *a, **k: type(
            "O",
            (),
            {"base_url": f"http://127.0.0.1:{NEW_ENGINE_PORT}"},
        )(),
    )
    assert _apply_via_engine(f"http://127.0.0.1:{OLD_ENGINE_PORT}", 1.0) == 3


def test_apply_cli_exits_2_when_status_errors_before_claim(monkeypatch) -> None:
    import apps.engine_core.update_channel as module

    transport = httpx.MockTransport(_apply_http_handler_status_connect_error_before_claim())
    monkeypatch.setattr(module.httpx, "Client", _mock_client_factory(module, transport))
    assert _apply_via_engine("http://127.0.0.1:8685", 1.0) == 2
