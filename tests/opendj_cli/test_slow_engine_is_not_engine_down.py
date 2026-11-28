"""A slow engine must not be reported as a dead one.

Found Mon 16 Nov testing the installed build on silver: health answered in 35 ms while a
library route took 40 s, and the opendj CLI and the MCP read tools (``app_state``,
``library``) answered ``engine_not_running`` ... "nothing answered there (ReadTimeout: timed
out)". httpx's ReadTimeout is a TransportError, so every ``except httpx.TransportError`` path
routes it to ``unreachable()``. Agents then restarted a healthy engine.

Regression lines:
- if the MCP library tool gets a ReadTimeout from a live engine then it says engine_not_running
- if ``opendj api`` gets a ReadTimeout from a live engine then it prints "nothing answered there"
  and exits with the no-engine code

Fixed: a ReadTimeout now reports ``engine_timeout`` naming the path and the timeout.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from apps.opendj_cli import api_cli
from apps.opendj_cli.origin import EngineOrigin

SLOW_PATH = "/api/v1/library/tracks"


def _origin(tmp_path: Path) -> EngineOrigin:
    lock = tmp_path / "engine.lock"
    lock.write_text("{}")
    return EngineOrigin(host="127.0.0.1", port=1, lock_path=lock, pid=1, role=None, boot_id=None)


def _read_timeout(_path: str) -> httpx.Response:
    raise httpx.ReadTimeout("timed out")


@pytest.mark.requirement("AGENT-15172")
def test_mcp_library_read_timeout_is_a_timeout_not_engine_down(tmp_path: Path) -> None:
    """[if] the library tool's request times out on a live engine [then] a timeout error names the path, not engine_not_running, [else stop]."""
    mcp_server = pytest.importorskip("apps.opendj_cli.mcp_server")
    with pytest.raises(Exception) as caught:
        mcp_server._library_do_request(_origin(tmp_path), _read_timeout, SLOW_PATH)
    document = json.loads(str(caught.value))
    assert document["error"] != "engine_not_running", document
    assert "timeout" in document["error"], document
    assert SLOW_PATH in document["message"], document


@pytest.mark.requirement("AGENT-15172")
def test_cli_api_read_timeout_is_a_timeout_not_engine_down(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj api GET times out on a live engine [then] stderr names the path and timeout, not "nothing answered", [else stop]."""
    origin = _origin(tmp_path)
    target = api_cli._BackendTarget(base_url=origin.base_url, origin=origin)

    class _SlowClient:
        def __init__(self, **_kwargs: object) -> None: ...
        def __enter__(self) -> _SlowClient:
            return self

        def __exit__(self, *_exc: object) -> None: ...
        def request(self, *_args: object, **_kwargs: object) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

    with (
        patch.object(api_cli, "resolve_backend_base_url", return_value=target),
        patch.object(api_cli.httpx, "Client", _SlowClient),
    ):
        code = api_cli.run(["GET", SLOW_PATH])
    err = capsys.readouterr().err
    assert "nothing answered" not in err, err
    assert SLOW_PATH in err and str(int(api_cli.REQUEST_TIMEOUT_S)) in err, err
    assert code != api_cli.EXIT_NO_ENGINE
