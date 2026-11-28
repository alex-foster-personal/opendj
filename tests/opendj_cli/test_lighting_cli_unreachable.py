"""opendj lighting with a lock present but a dead engine names the origin (issue #15307).

Regression (main 5f0869c21a03, Thu 12 Nov 2026): ``opendj lighting scenes`` and
``look`` handed an exception object, not text, to the refusal printer when the
lock existed but nothing answered at its origin; the fix shipped with no test.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from apps.opendj_cli import EXIT_NO_ENGINE
from apps.opendj_cli.__main__ import main


def _dead_engine_lock(tmp_path: Path) -> tuple[Path, str]:
    """A lock naming a loopback port that refuses connections, and that origin."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    lock = tmp_path / ".engine.lock"
    lock.write_text(json.dumps({"host": "127.0.0.1", "port": port}), encoding="utf-8")
    return lock, f"http://127.0.0.1:{port}"


def test_scenes_json_with_a_dead_engine_is_one_engine_unreachable_object(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the lock names a refusing port and opendj --json lighting scenes runs [then] it exits EXIT_NO_ENGINE with one engine_unreachable JSON object whose message names the origin, [else stop]."""
    lock, origin = _dead_engine_lock(tmp_path)
    assert main(["--json", "--lock", str(lock), "lighting", "scenes"]) == EXIT_NO_ENGINE
    document = json.loads(capsys.readouterr().out)
    assert document["error"]["code"] == "engine_unreachable"
    assert isinstance(document["error"]["message"], str)
    assert origin in document["error"]["message"]


def test_look_text_with_a_dead_engine_names_the_origin_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the lock names a refusing port and opendj lighting look runs without --json [then] it exits EXIT_NO_ENGINE and stderr names the origin with no traceback, [else stop]."""
    lock, origin = _dead_engine_lock(tmp_path)
    assert main(["--lock", str(lock), "lighting", "look"]) == EXIT_NO_ENGINE
    err = capsys.readouterr().err
    assert origin in err
    assert "Traceback" not in err
