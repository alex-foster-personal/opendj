"""The odj-audio supervisor driving the real Rust binary (GSD plan 20-02).

Split from ``test_audio_engine.py``, whose stand-in engine covers each lifecycle
branch: these build ``odj-audio`` from this checkout and pin it, then connect to
its socket with the token the route publishes and load a real file on stdio.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from apps.engine_core.audio_engine import (
    BIN_ENV,
    AudioEngineError,
    AudioEngineSupervisor,
    resolve_binary,
)
from apps.engine_core.audio_engine_api import AUDIO_ENGINE_PATH
from apps.shared import platform_paths
from tests.engine_core.test_audio_engine import _app, _wait_for, pid_is_running
from tests.engine_core.test_audio_engine_windows import kill_if_running, supervisor_process
from tests.rust_build_env import build_audio_engine


# ----- the real engine -----------------------------------------------------------
@pytest.fixture(scope="module")
def real_engine_env() -> dict[str, str]:
    """The environment for a supervisor running odj-audio built from THIS checkout.

    Rebuilt every run and pinned with ``ODJ_AUDIO_BIN``: without that the
    supervisor takes the newest binary under ``apps/audio-engine/target``, which
    on a self-hosted CI runner can be a leftover from another branch's job, so
    the test would exercise someone else's engine.
    """
    built = build_audio_engine(platform_paths.PROJECT_ROOT / "apps" / "audio-engine")
    env = {**os.environ, BIN_ENV: str(built)}
    assert resolve_binary(env, platform_paths.PROJECT_ROOT).path == built
    return env


def test_the_real_engine_takes_commands_over_the_published_socket(
    real_engine_env: dict[str, str],
) -> None:
    websockets = pytest.importorskip("websockets.sync.client")
    sup = AudioEngineSupervisor(environ=real_engine_env, repo_root=platform_paths.PROJECT_ROOT)
    try:
        client = _app(sup)
        assert client.post(f"{AUDIO_ENGINE_PATH}/start", json={"clock": "wall"}).status_code == 200
        _wait_for(lambda: client.get(AUDIO_ENGINE_PATH).json()["state"] == "running")
        body = client.get(AUDIO_ENGINE_PATH).json()
        # Without the token the engine refuses the socket.
        with pytest.raises(Exception, match="401"):
            websockets.connect(body["ws_url"], open_timeout=5)
        with websockets.connect(f"{body['ws_url']}?token={body['token']}", open_timeout=5) as ws:
            assert json.loads(ws.recv(timeout=5))["type"] == "hello"
            ws.send(json.dumps({"id": "x", "cmd": {"type": "crossfader", "value": 0.25}}))
            seen_result = seen_state = False
            deadline = time.monotonic() + 10
            while not (seen_result and seen_state) and time.monotonic() < deadline:
                msg = json.loads(ws.recv(timeout=5))
                if msg["type"] == "result" and msg["id"] == "x":
                    assert msg["ok"] is True
                    seen_result = True
                if msg["type"] == "state" and msg["mixer"]["crossfader"] == 0.25:
                    seen_state = True
            assert seen_result and seen_state
        pid = body["pid"]
        assert pid_is_running(pid), "the published pid is not the engine's"
        assert client.post(f"{AUDIO_ENGINE_PATH}/stop").json()["last_exit_code"] == 0
        assert not pid_is_running(pid)
    finally:
        sup.stop()


def _write_tone(wav: Path) -> None:
    import math
    import struct
    import wave

    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        frames = b"".join(
            struct.pack("<hh", v, v)
            for v in (int(8000 * math.sin(2 * math.pi * 440 * i / 48000)) for i in range(48000))
        )
        w.writeframes(frames)


def test_the_real_engine_loads_a_file_sent_on_stdio(tmp_path: Path, real_engine_env: dict[str, str]) -> None:
    wav = tmp_path / "tone.wav"
    _write_tone(wav)
    sup = AudioEngineSupervisor(environ=real_engine_env, repo_root=platform_paths.PROJECT_ROOT)
    try:
        sup.start("wall")
        _wait_for(lambda: sup.status()["state"] == "running")
        grid = [{"n": (i % 4) + 1, "time_ms": i * 500.0} for i in range(2)]
        assert sup.command({"type": "load", "deck": 1, "path": str(wav), "beatgrid": grid, "bpm": 120})["ok"]
        with pytest.raises(AudioEngineError) as e:
            sup.command({"type": "load", "deck": 2, "path": str(tmp_path / "missing.wav")})
        assert e.value.code in ("io", "decode"), e.value.code
    finally:
        sup.stop()


def test_the_real_engine_takes_and_names_tracks_outside_the_ansi_code_page(
    tmp_path: Path, real_engine_env: dict[str, str]
) -> None:
    # A library is full of these. The path goes to the engine as JSON and its
    # refusals come back as UTF-8; on Windows neither may pass through the
    # machine's code page (Windows-1252 has no Cyrillic, and no byte 9D).
    folder = tmp_path / "Ночь é"
    folder.mkdir()
    wav = folder / "тон.wav"
    _write_tone(wav)
    missing = folder / "нет.wav"
    sup = AudioEngineSupervisor(environ=real_engine_env, repo_root=platform_paths.PROJECT_ROOT)
    try:
        sup.start("wall")
        _wait_for(lambda: sup.status()["state"] == "running")
        assert sup.command({"type": "load", "deck": 1, "path": str(wav)}, timeout_s=20)["ok"]
        with pytest.raises(AudioEngineError) as e:
            sup.command({"type": "load", "deck": 2, "path": str(missing)}, timeout_s=20)
        assert e.value.code == "io", e.value.code
        assert str(missing) in str(e.value), "the refusal does not name the file as it is spelled"
        # Control: the supervisor still reads the engine after that line.
        assert sup.command({"type": "crossfader", "value": 0.25}, timeout_s=20)["ok"]
    finally:
        sup.stop()


def test_the_real_engine_exits_when_its_supervising_process_is_killed(
    tmp_path: Path, real_engine_env: dict[str, str]
) -> None:
    # Killed, not stopped: nothing in the supervising process runs, so only
    # what the kernel does with its handles can end the engine.
    proc, status = supervisor_process(tmp_path, real_engine_env, engine="real", then="wait")
    pid = status["pid"]
    try:
        assert status["state"] == "running", status
        # Control: the engine is alive while its supervisor is.
        assert pid_is_running(pid)
        proc.kill()
        proc.wait(10)
        _wait_for(lambda: not pid_is_running(pid), timeout_s=10.0)
    finally:
        proc.kill()
        kill_if_running(pid)


@pytest.mark.skipif(os.name == "nt", reason="POSIX stop signals; Windows has no SIGTERM return code")
def test_the_real_engine_stopped_by_sigterm_stays_stopped_and_sigkill_restarts(
    real_engine_env: dict[str, str],
) -> None:
    """NAE-8118b against the real binary: how odj-audio itself dies on each signal.

    The stand-in engine in ``test_audio_engine.py`` covers the branch; this pins
    that the real engine's exit on SIGTERM reads as a stop signal (not a code the
    supervisor would restart on), and that SIGKILL still restarts it.
    """
    import signal

    sup = AudioEngineSupervisor(environ=real_engine_env, repo_root=platform_paths.PROJECT_ROOT)
    try:
        client = _app(sup)
        assert client.post(f"{AUDIO_ENGINE_PATH}/start", json={"clock": "wall"}).status_code == 200
        _wait_for(lambda: client.get(AUDIO_ENGINE_PATH).json()["state"] == "running")

        # SIGKILL is a crash: a new engine process comes up.
        first = client.get(AUDIO_ENGINE_PATH).json()["pid"]
        os.kill(first, signal.SIGKILL)
        _wait_for(
            lambda: (b := client.get(AUDIO_ENGINE_PATH).json())["state"] == "running" and b["pid"] not in (None, first)
        )

        # SIGTERM from outside (the desktop shell quitting) is a stop.
        second = client.get(AUDIO_ENGINE_PATH).json()["pid"]
        os.kill(second, signal.SIGTERM)
        _wait_for(lambda: client.get(AUDIO_ENGINE_PATH).json()["state"] == "stopped")
        body = client.get(AUDIO_ENGINE_PATH).json()
        assert "SIGTERM" in (body["error"] or ""), body
        time.sleep(1.0)
        after = client.get(AUDIO_ENGINE_PATH).json()
        assert after["state"] == "stopped", after
        with pytest.raises(ProcessLookupError):
            os.kill(second, 0)
    finally:
        sup.stop()
