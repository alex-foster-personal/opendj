"""Hub machine-name override on ``engine_core serve`` (issue #13087).

[if] serve supplies a hub name via flag or env [then] boot publishes it before Uvicorn, [else stop].
"""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest

from apps.engine_core import boot
from apps.engine_core.__main__ import HUB_MACHINE_NAME_ENV, build_parser
from apps.engine_core.config import apply_env_contract, build_config, prepare_layout

_SERVE_REQ = "PLATFORM-16384"

pytestmark = pytest.mark.requirement(_SERVE_REQ)

_DATA_DIR = "/var/tmp/opendj-serve-argparse-data"
_PORT = "8686"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _parse_serve(monkeypatch: pytest.MonkeyPatch, *extra: str) -> Any:
    argv = ["serve", "--data-dir", _DATA_DIR, "--port", _PORT, *extra]
    return build_parser().parse_args(argv)


def test_machine_name_flag_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] serve gets --machine-name booth-a [then] parsed name is booth-a, [else stop]."""
    monkeypatch.delenv(HUB_MACHINE_NAME_ENV, raising=False)
    monkeypatch.setenv(HUB_MACHINE_NAME_ENV, "booth-env")
    args = _parse_serve(monkeypatch, "--machine-name", "booth-a")
    assert args.machine_name == "booth-a"


def test_machine_name_from_env_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] only MDT_HUB_MACHINE_NAME is set [then] parsed name is the env value, [else stop]."""
    monkeypatch.setenv(HUB_MACHINE_NAME_ENV, "booth-env")
    args = _parse_serve(monkeypatch)
    assert args.machine_name == "booth-env"


def test_machine_name_cli_wins_over_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] CLI and env both supply a name [then] parsed name is the CLI value, [else stop]."""
    monkeypatch.setenv(HUB_MACHINE_NAME_ENV, "booth-env")
    args = _parse_serve(monkeypatch, "--machine-name", "booth-a")
    assert args.machine_name == "booth-a"


def test_machine_name_absent_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] neither flag nor env is set [then] parsed machine_name is None, [else stop]."""
    monkeypatch.delenv(HUB_MACHINE_NAME_ENV, raising=False)
    args = _parse_serve(monkeypatch)
    assert args.machine_name is None


def test_sync_hub_machine_name_published_before_uvicorn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] serve gets machine_name booth-a [then] state is set before Uvicorn run, [else stop]."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    port = _free_port()
    cfg = build_config(data_dir, "127.0.0.1", port)
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    apply_env_contract(cfg)
    prepare_layout(cfg)

    published: list[object] = []

    class _StubServer:
        started = True

        def __init__(self, config: Any, **kwargs: object) -> None:
            published.append(getattr(config.app.state, "sync_hub_machine_name", None))

        def run(self) -> None:
            return None

    monkeypatch.setattr(boot, "EarlyShutdownServer", _StubServer)
    boot.serve(cfg, log_level="error", machine_name="booth-a")
    assert published == ["booth-a"]
