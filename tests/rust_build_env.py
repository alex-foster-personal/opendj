"""Build odj-audio (apps/audio-engine) for the tests that drive the real binary.

The pytest shard hosts are not all provisioned for this crate: signalsmith-stretch
runs bindgen, which needs libclang, and some shard runners have none. Those hosts
report UNAVAILABLE rather than a verdict; the contracts job, whose Rust step
already builds this crate, reruns these tests with ``MDT_REQUIRE_AUDIO_ENGINE_BUILD=1``
so the same gap fails there instead of skipping.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import NoReturn

import pytest

REQUIRE_ENV = "MDT_REQUIRE_AUDIO_ENGINE_BUILD"
# bindgen's own panic text when clang-sys finds no libclang shared library.
NO_LIBCLANG = "Unable to find libclang"
# alsa-sys's build script when pkg-config finds no ALSA development files (Linux).
NO_ALSA = "`alsa` required by crate `alsa-sys`"


def bindgen_env(environ: Mapping[str, str]) -> dict[str, str]:
    """``environ`` with gcc's builtin headers added for bindgen, as ci.yml's cargo step does.

    signalsmith-stretch runs bindgen, and the CI runners' libclang ships without
    its resource headers ('stddef.h' file not found). Appended, so flags already
    set are kept; left alone where gcc has no include dir to give.

    Left alone on Windows too. The MSVC build finds the Visual Studio headers
    by itself (measured with a libclang that ships no resource headers), and
    a directory given here is searched before them, so a MinGW gcc that
    happens to be on PATH would hand bindgen another compiler's stddef.h.
    """
    env = dict(environ)
    if sys.platform == "win32":
        return env
    gcc = shutil.which("gcc")
    if gcc is None:
        return env
    include = subprocess.run(
        [gcc, "-print-file-name=include"], capture_output=True, text=True, check=False
    ).stdout.strip()
    if include and Path(include).is_absolute() and Path(include).is_dir():
        extra = env.get("BINDGEN_EXTRA_CLANG_ARGS", "")
        env["BINDGEN_EXTRA_CLANG_ARGS"] = f"{extra} -I{include}".strip()
    return env


def _unavailable(reason: str) -> NoReturn:
    """Skip as a capability report, or fail where the build is required."""
    if os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{reason}, and {REQUIRE_ENV}=1 requires the build")
    pytest.skip(f"UNAVAILABLE: {reason}; the contracts job runs this with {REQUIRE_ENV}=1")
    # Never reached: both calls above raise. Said outright for a type checker
    # that runs without pytest installed and so cannot know it.
    raise AssertionError("pytest.skip returned")


def require_cargo() -> str:
    """The cargo on PATH, or the same UNAVAILABLE skip as a build without one.

    For tests that run ``cargo test`` themselves instead of :func:`build_audio_engine`; a
    checkout without the Rust toolchain (the README's build steps need none) skips them.
    """
    cargo = shutil.which("cargo")
    if cargo is None:
        _unavailable("no cargo here, so the Rust tests cannot run from this checkout")
    return cargo


def build_audio_engine(crate: Path, *, features: tuple[str, ...] = ()) -> Path:
    """``cargo build`` odj-audio in ``crate`` and return the debug binary.

    Rebuilt every call (cargo does nothing when it is fresh) so a stale binary
    can't answer. Only a missing cargo or libclang (or, for a ``features``
    build, ALSA's headers) is UNAVAILABLE; any other build failure fails the
    test with cargo's stderr. A ``features`` build gets its own target dir, so
    it never overwrites the default build other tests run concurrently.
    """
    # The cargo that is found is the one that is run: Windows starts a bare
    # name only when it is an .exe, while ``shutil.which`` also finds a
    # cargo.cmd or cargo.bat shim.
    cargo = shutil.which("cargo")
    if cargo is None:
        _unavailable("no cargo here, so odj-audio cannot be built from this checkout")
    target = crate / "target"
    extra: list[str] = []
    if features:
        target = target / ("features-" + "-".join(features))
        extra = ["--features", ",".join(features), "--target-dir", str(target)]
    result = subprocess.run(
        [
            cargo,
            "build",
            "--quiet",
            "--bin",
            "odj-audio",
            "--manifest-path",
            str(crate / "Cargo.toml"),
            *extra,
        ],
        capture_output=True,
        text=True,
        check=False,
        env=bindgen_env(os.environ),
    )
    if result.returncode != 0:
        if NO_LIBCLANG in result.stderr:
            _unavailable("no libclang here, so bindgen cannot build signalsmith-stretch")
        if features and NO_ALSA in result.stderr:
            _unavailable("no ALSA development files here, so the device feature cannot build")
        pytest.fail(f"cargo build of odj-audio exited {result.returncode}:\n{result.stderr[-4000:]}")
    return target / "debug" / ("odj-audio.exe" if sys.platform == "win32" else "odj-audio")


def run_cargo_lib_tests(
    crate: Path, names: tuple[str, ...], *, exact: bool = False
) -> subprocess.CompletedProcess[str]:
    """``cargo test --lib`` the named Rust unit tests in ``crate`` and return the run.

    Same host contract as ``build_audio_engine``: bindgen gets gcc's builtin
    headers, and only a missing cargo or libclang is UNAVAILABLE. Any other
    outcome is returned for the caller to assert on, stderr included.
    """
    cargo = shutil.which("cargo")
    if cargo is None:
        _unavailable("no cargo here, so odj-audio's Rust tests cannot run from this checkout")
    result = subprocess.run(
        [
            cargo,
            "test",
            "--manifest-path",
            str(crate / "Cargo.toml"),
            "--lib",
            "--",
            *names,
            *(["--exact"] if exact else []),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=crate,
        env=bindgen_env(os.environ),
    )
    if result.returncode != 0 and NO_LIBCLANG in result.stderr:
        _unavailable("no libclang here, so bindgen cannot build signalsmith-stretch")
    return result
