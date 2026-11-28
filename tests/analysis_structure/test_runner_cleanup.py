"""All-In-One runner Demucs cleanup (STRUCT-03).

[if] STRUCT-03 holds [then] stems are deleted after each track and failed deletes fail the track, [else stop].
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from apps.analysis_structure import allin1_runner

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNNER = REPO_ROOT / "apps/analysis_structure/allin1_runner.py"
DEFAULT_AUDIO = REPO_ROOT / "tests/fixtures/app-acceptance/library/01-acceptance-pulse.mp3"

MDT_ALLIN1_MODEL_TESTS = os.environ.get("MDT_ALLIN1_MODEL_TESTS") == "1"
REAL_PATH_UNAVAILABLE = (
    "UNAVAILABLE: needs uv, network, and the all-in-one PEP 723 env; "
    "set MDT_ALLIN1_MODEL_TESTS=1 to run"
)

pytestmark = pytest.mark.requirement("STRUCT-03")


def _fake_allin1(monkeypatch: pytest.MonkeyPatch) -> None:
    def analyze(path, *, demix_dir, spec_dir, **_kw):
        stem_dir = Path(demix_dir) / "htdemucs" / Path(path).stem
        stem_dir.mkdir(parents=True)
        (stem_dir / "drums.wav").write_bytes(b"x")
        Path(spec_dir).mkdir(parents=True)
        return types.SimpleNamespace(segments=[], bpm=120, beats=[], downbeats=[])

    monkeypatch.setitem(sys.modules, "allin1", types.SimpleNamespace(analyze=analyze))
    monkeypatch.setattr(allin1_runner, "_envelopes_or_error", lambda _d: {"envelopes": None, "envelopes_error": None})


def _run_runner_json(argv: list[str], *, timeout_s: float = 900.0) -> tuple[int, dict[str, object] | None, str]:
    proc = subprocess.run(
        ["uv", "run", "--no-project", "--script", str(RUNNER), *argv],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    if not proc.stdout.strip():
        return proc.returncode, None, proc.stderr
    try:
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
    except json.JSONDecodeError:
        return proc.returncode, None, proc.stderr or proc.stdout
    return proc.returncode, payload, proc.stderr


def _probe_runtime() -> dict[str, object]:
    code, payload, stderr = _run_runner_json(["--probe-runtime"], timeout_s=300.0)
    if code == 0 and payload is not None:
        return payload
    return {
        "allin1_import": f"probe_failed: exit {code} ({stderr.strip()[-200:] if stderr else 'no stderr'})",
        "audio_present": DEFAULT_AUDIO.is_file(),
        "audio_path": str(DEFAULT_AUDIO),
    }


def _runtime_capable(probe: dict[str, object]) -> bool:
    return probe.get("allin1_import") == "ok" and bool(probe.get("audio_present"))


def _unavailable_reason(probe: dict[str, object]) -> str:
    parts: list[str] = []
    if probe.get("allin1_import") != "ok":
        parts.append(f"allin1 import failed ({probe.get('allin1_import')})")
    if not probe.get("audio_present"):
        parts.append(f"acceptance audio missing ({probe.get('audio_path')})")
    return "UNAVAILABLE: " + "; ".join(parts) + " (real-path STRUCT-03 cleanup unmeasured here)"


def test_probe_runtime_reports_acceptance_audio_in_app_venv() -> None:
    """[if] probe_runtime runs in app venv [then] default audio path is present, [else stop]."""
    probe = allin1_runner.probe_runtime()
    assert probe["audio_present"] is True
    assert Path(str(probe["audio_path"])) == DEFAULT_AUDIO


def test_fake_cleanup_removes_demucs_workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a fake allin1 writes stems [then] _analyze_one deletes the work dir, [else stop]."""
    _fake_allin1(monkeypatch)
    work = tmp_path / "t0"
    doc = allin1_runner._analyze_one(tmp_path / "song.mp3", "cpu", work)
    assert doc["status"] == "ok"
    # CONTROL for the absence claim: the fake did write a stem under work.
    assert not work.exists()


def test_a_failed_delete_fails_the_track(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] Demucs byproduct delete fails [then] the track raises instead of ok, [else stop]."""
    _fake_allin1(monkeypatch)
    monkeypatch.setattr(allin1_runner.shutil, "rmtree", lambda *_a, **_k: None)
    work = tmp_path / "t0"
    with pytest.raises(RuntimeError, match="could not delete Demucs byproducts"):
        allin1_runner._analyze_one(tmp_path / "song.mp3", "cpu", work)
    assert (work / "demix" / "htdemucs" / "song" / "drums.wav").is_file()


def test_real_path_reports_unavailable_when_deps_missing() -> None:
    """[if] allin1 or real media missing [then] real cleanup skips UNAVAILABLE, [else stop]."""
    if not MDT_ALLIN1_MODEL_TESTS:
        pytest.skip(REAL_PATH_UNAVAILABLE)
    probe = _probe_runtime()
    if _runtime_capable(probe):
        return
    reason = _unavailable_reason(probe)
    assert reason.startswith("UNAVAILABLE:")
    pytest.skip(reason)


@pytest.mark.slow
def test_real_analyzer_removes_demucs_workdir(tmp_path: Path) -> None:
    """[if] real allin1 and audio present [then] htdemucs work dir is gone after ok, [else stop]."""
    if not MDT_ALLIN1_MODEL_TESTS:
        pytest.skip(REAL_PATH_UNAVAILABLE)
    probe = _probe_runtime()
    if not _runtime_capable(probe):
        pytest.skip(_unavailable_reason(probe))

    work = tmp_path / "t0"
    env = {**os.environ, "MDT_ALLIN1_ASSERT_STEMS_BEFORE_CLEANUP": "1"}
    proc = subprocess.run(
        [
            "uv",
            "run",
            "--no-project",
            "--script",
            str(RUNNER),
            "--analyze-one",
            str(DEFAULT_AUDIO),
            "--work-dir",
            str(work),
            "--device",
            "cpu",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=900.0,
        check=False,
        env=env,
    )
    assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    doc = json.loads(proc.stdout.strip().splitlines()[-1])
    assert doc["status"] == "ok"
    assert not work.exists(), "Demucs byproducts must not outlive a successful track"
