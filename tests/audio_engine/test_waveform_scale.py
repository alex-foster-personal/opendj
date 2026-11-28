"""Waveform engine peak scaling through the odj-audio decode path (issue #15350).

- [if] a mono full-scale decoded buffer is analyzed [then] low band must not read half-scale, [else stop].
- [if] a stereo full-scale decoded buffer is analyzed [then] low band must not read half-scale, [else stop].
- [if] a non-finite sample reaches waveform scaling [then] peaks must not encode full-scale, [else stop].
- [if] the host is not Linux and CC/CXX are unset [then] no GNU compiler is forced on cargo, [else stop].
- [if] the host is Linux and CC/CXX are unset [then] gcc/g++ defaults are set, [else stop].
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from apps.shared import platform_paths
from tests.rust_build_env import bindgen_env

pytestmark = pytest.mark.requirement("NATIVE-21")

CRATE = platform_paths.PROJECT_ROOT / "apps" / "audio-engine"


def _cargo_env() -> dict[str, str]:
    env = bindgen_env(os.environ)
    if sys.platform == "linux":
        env.setdefault("CXX", "g++")
        env.setdefault("CC", "gcc")
        env.setdefault("RUSTFLAGS", "-C link-arg=-L/usr/lib/gcc/x86_64-linux-gnu/13")
    return env


def _cargo_waveform_scale_tests() -> subprocess.CompletedProcess[str]:
    cargo = shutil.which("cargo")
    if cargo is None:
        pytest.skip("UNAVAILABLE: no cargo here")
    return subprocess.run(
        [cargo, "test", "--locked", "--test", "waveform_scale"],
        cwd=CRATE,
        env=_cargo_env(),
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture(scope="module", name="rust_waveform_scale")
def _rust_waveform_scale() -> subprocess.CompletedProcess[str]:
    done = _cargo_waveform_scale_tests()
    if done.returncode != 0 and "Unable to find libclang" in done.stderr:
        pytest.skip("UNAVAILABLE: bindgen needs libclang for odj-audio")
    if done.returncode != 0 and "fatal error" in done.stderr and "complex" in done.stderr:
        pytest.skip("UNAVAILABLE: odj-audio build needs a C++ stdlib with <complex>")
    return done


def test_mono_full_scale_through_engine_waveform_path_is_not_half_scale(
    rust_waveform_scale: subprocess.CompletedProcess[str],
) -> None:
    """[if] mono full-scale WAV is analyzed [then] low band is not half-scale, [else stop]."""
    assert rust_waveform_scale.returncode == 0, rust_waveform_scale.stderr[-4000:]
    assert "mono_full_scale_decoded_buffer_is_not_half_scale ... ok" in rust_waveform_scale.stdout


def test_stereo_full_scale_through_engine_waveform_path_is_not_half_scale(
    rust_waveform_scale: subprocess.CompletedProcess[str],
) -> None:
    """[if] stereo full-scale WAV is analyzed [then] low band is not half-scale, [else stop]."""
    assert rust_waveform_scale.returncode == 0, rust_waveform_scale.stderr[-4000:]
    assert "stereo_full_scale_decoded_buffer_is_not_half_scale ... ok" in rust_waveform_scale.stdout


def test_non_finite_samples_do_not_encode_as_full_scale_peaks(
    rust_waveform_scale: subprocess.CompletedProcess[str],
) -> None:
    """[if] non-finite samples reach scaling [then] peaks stay below full-scale, [else stop]."""
    assert rust_waveform_scale.returncode == 0, rust_waveform_scale.stderr[-4000:]
    assert "non_finite_sample_does_not_encode_as_full_scale_peak ... ok" in rust_waveform_scale.stdout


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_cargo_env_leaves_compiler_choice_to_cargo_off_linux(monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    """[if] the host is not Linux and CC/CXX are unset [then] no GNU compiler is forced on cargo, [else stop]."""
    monkeypatch.delenv("CC", raising=False)
    monkeypatch.delenv("CXX", raising=False)
    monkeypatch.delenv("RUSTFLAGS", raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    env = _cargo_env()
    assert "CC" not in env
    assert "CXX" not in env
    assert "RUSTFLAGS" not in env


def test_cargo_env_sets_gnu_defaults_on_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the host is Linux and CC/CXX are unset [then] gcc/g++ defaults are set, [else stop]."""
    monkeypatch.delenv("CC", raising=False)
    monkeypatch.delenv("CXX", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    env = _cargo_env()
    assert env["CC"] == "gcc"
    assert env["CXX"] == "g++"
