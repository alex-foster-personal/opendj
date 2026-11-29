"""Shared helpers for library verdict backfill tests (LYR-06).

Fixtures, skip markers, and ffmpeg/WAV bundle writers used by sibling test modules.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from apps.lyrics import library_verdicts
from apps.vocals import cache as vcache
from apps.vocals import from_stems as vfrom_stems
from apps.webui.server.stem_artifacts import (
    STEM_PARTS,
    StemBundle,
)

SR = 44100
#: The loud-vocal fixture is split into a true-silent lead-in followed by a
#: tone, rather than one constant tone for the whole clip -- see
#: ``_render_segmented_mp3`` for why a constant ratio breaks the coverage
#: worker's adaptive threshold. The quiet-vocal fixture stays one constant
#: silent/loud clip each, so total duration must match either shape.
_LEAD_SILENCE_S = 1.0
_TONE_S = 2.0
DURATION_S = _LEAD_SILENCE_S + _TONE_S
_MP3_SUPPORTS_V1 = True
try:
    from apps.webui.server.stem_artifacts import read_stem_container_metadata  # noqa: F401
except ImportError:
    _MP3_SUPPORTS_V1 = False

requires_mp3_loader = pytest.mark.skipif(
    not _MP3_SUPPORTS_V1,
    reason=(
        "apps.webui.server.stem_artifacts does not yet load v1 MP3 parts; "
        "depends on PR #2593 (fix(stems): v1 bundles load MP3 and FLAC parts "
        "by their own container), which must merge before this suite is green"
    ),
)
requires_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
#: mode-000 only blocks reads for a NON-root process -- root bypasses
#: filesystem permission checks entirely (the kernel, not this project's
#: code, decides that), so any fixture built on ``os.chmod(0o000)`` cannot
#: be produced for real under root. Rebutted rather than mocked: skipped in
#: that one environment, stating why, while sibling real fixtures (a
#: removed file, a directory where a file is expected) still exercise the
#: same code path. Defined once here (not per-use-site) so every skipif
#: below shares the SAME probe.
_RUNNING_AS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
#: Tests that render real MP3 fixtures AND run them through the actual
#: coverage decode (``derive_worker_result``) need all three: ffmpeg to
#: render the fixture, PR #2593 to load it, and the ``analysis`` extra
#: (soundfile/numpy) to decode it. Tests that only exercise a guard which
#: short-circuits BEFORE loading (reserved, has-words) or before decoding
#: (dry-run, corrupt bundle) need a strict subset -- applied individually per
#: test below so a missing ``analysis`` extra never hides an otherwise-
#: runnable guard test behind an unrelated skip.


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """Shadows ``tests.lyrics.conftest.data_dir``: a data dir whose
    ``state/`` exists but holds NO reserved-100 file, which is what a fresh
    install looks like, so every backfill in this suite runs the default
    ``include_reserved=False`` path over an absent reservation. Tests about a
    genuinely reserved track write the file themselves."""
    path = tmp_path / "data"
    (path / "state").mkdir(parents=True, exist_ok=True)
    return path


# -----------------------------------------------------------------------------
# fixtures: real ffmpeg-rendered MP3 stem bundles
# -----------------------------------------------------------------------------
def _render_mp3(path: Path, *, silent: bool) -> None:
    source = (
        f"anullsrc=r={SR}:cl=stereo:d={DURATION_S}"
        if silent
        else f"sine=frequency=440:duration={DURATION_S}:sample_rate={SR}"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            source,
            "-ac",
            "2",
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
    )


def _render_segmented_mp3(path: Path) -> None:
    """True silence for ``_LEAD_SILENCE_S``, then a loud tone for ``_TONE_S``.

    ``scripts/vocal_region_worker.py::thresholds_for_ratio`` only trusts the
    calibrated 0.10/0.05 hysteresis pair when the vocals/mix ratio envelope
    dips below ``OFF_RATIO`` at least once. A clip that is a tone for its
    entire duration never dips -- the mix IS the vocals stem when the other
    three parts are true silence, so the ratio is a constant ~1.0 -- and
    ``thresholds_for_ratio`` reads that as hysteresis stuck on and adapts a
    threshold ABOVE the envelope's own ceiling (base + ADAPT_MARGIN, where
    base is that same constant), so no region ever opens and coverage comes
    back 0.0 regardless of how loud the vocal actually is. A real demucs
    bundle almost never has this shape (leakage gives the ratio genuine
    variance); this fixture reproduces that variance directly so the loud
    tone is actually detected as vocal presence rather than accidentally
    exercising the adapted-threshold escape hatch.
    """
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=r={SR}:cl=stereo:d={_LEAD_SILENCE_S}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={_TONE_S}:sample_rate={SR}",
            "-filter_complex",
            "[0:a][1:a]concat=n=2:v=0:a=1[out]",
            "-map",
            "[out]",
            "-ac",
            "2",
            "-codec:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
    )


def _write_bundle(root: Path, stable_id: str, *, vocal_loud: bool, source_sha256: str = "a" * 64) -> Path:
    """A demucs4 v1 bundle: vocals loud/silent, the other three parts the
    opposite, so coverage lands unambiguously on one side of both bands
    (NO_LYRICS_MAX_COVERAGE 12.5 / SPARSE_MAX_COVERAGE 25.0). The loud-vocal
    case uses :func:`_render_segmented_mp3` (see its docstring): a constant
    tone for the whole clip pins the vocals/mix ratio at a constant value,
    which the coverage worker misreads as leakage-stuck-on and silently
    zeroes out."""
    bundle_dir = root / stable_id
    bundle_dir.mkdir(parents=True)
    for part in STEM_PARTS:
        loud = vocal_loud if part == "vocals" else not vocal_loud
        if part == "vocals" and loud:
            _render_segmented_mp3(bundle_dir / f"{part}.mp3")
        else:
            _render_mp3(bundle_dir / f"{part}.mp3", silent=not loud)
    manifest = {
        "schema_version": 1,
        "stable_id": stable_id,
        "model": {"name": "htdemucs", "version": "4.0.1"},
        "source": {"path": f"/music/{stable_id}.flac", "sha256": source_sha256},
        "files": {part: f"{part}.mp3" for part in STEM_PARTS},
    }
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle_dir


def _write_corrupt_bundle(root: Path, stable_id: str) -> Path:
    """A manifest whose vocals.mp3 has no MPEG sync word at all."""
    bundle_dir = root / stable_id
    bundle_dir.mkdir(parents=True)
    for part in STEM_PARTS:
        (bundle_dir / f"{part}.mp3").write_bytes(b"not an mp3 frame at all")
    manifest = {
        "schema_version": 1,
        "stable_id": stable_id,
        "model": {"name": "htdemucs", "version": "4.0.1"},
        "source": {"path": f"/music/{stable_id}.flac", "sha256": "b" * 64},
        "files": {part: f"{part}.mp3" for part in STEM_PARTS},
    }
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle_dir


def _write_wav_bundle(
    root: Path,
    stable_id: str,
    *,
    duration_s: float = 1.0,
    sr: int = 8000,
    source_sha256: str = "a" * 64,
) -> Path:
    """A stdlib-only (``wave`` module) v1 bundle: silence in every part.

    Unlike :func:`_write_bundle`, this never depends on ffmpeg or on PR
    #2593's MP3/FLAC loader -- WAV parts already load on main -- so tests
    using it run in every environment, including this repo's ``dev``-extra
    venv, which has neither ffmpeg nor the ``analysis`` extra installed.
    Content is irrelevant: these bundles only feed the vocal-cache IDENTITY
    guard (:func:`apps.lyrics.library_verdicts._cached_coverage_pct`), never
    a real coverage decode (which needs ``soundfile``, unavailable here).
    """
    bundle_dir = root / stable_id
    bundle_dir.mkdir(parents=True)
    n_frames = int(duration_s * sr)
    for part in STEM_PARTS:
        with wave.open(str(bundle_dir / f"{part}.wav"), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sr)
            wav_file.writeframes(b"\x00\x00" * n_frames)
    manifest = {
        "schema_version": 1,
        "stable_id": stable_id,
        "model": {"name": "htdemucs", "version": "4.0.1"},
        "source": {"path": f"/music/{stable_id}.flac", "sha256": source_sha256},
        "files": {part: f"{part}.wav" for part in STEM_PARTS},
    }
    (bundle_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle_dir


def _write_publishable_bundle(root: Path, stable_id: str, *, model_version: str = "4.0.1") -> Path:
    """A schema v3 MP3 demucs bundle a writer can swap in (#16735 admits nothing older, #17091).

    Staged unadmitted: publication measures its real source and stamps it.
    """
    from tests.stems.v3_bundle import write_source, write_v3_bundle

    source = write_source(root.parent / f"{root.name}-sources" / f"{stable_id}.mp3")
    return write_v3_bundle(
        root / stable_id,
        stable_id,
        source,
        parts=STEM_PARTS,
        layout="demucs4",
        model={"name": "htdemucs", "version": model_version},
        admitted=False,
    )


def _stems_root(data_dir: Path) -> Path:
    return data_dir / "state" / "stems"


def require_pinnable_stem_parts(bundle: StemBundle) -> None:
    """Skip when hard links are unavailable so decode must hold the bundle lock.

    The fifo_part mid-decode swap tests mirror ``tests/vocals/test_from_stems.py``:
    they only model an unlocked decode where a writer can run while a part reads.
    """
    from apps.stems.stem_waveform import pin_files, remove_waveform_pins

    parts = sorted(bundle.files)
    scratch, _pinned = pin_files([bundle.files[part] for part in parts])
    if scratch is None:
        pytest.skip("parts could not be hard-linked on this volume; FIFO mid-decode needs unlocked decode")
    remove_waveform_pins(scratch)


def _write_bundle_dir_stub(root: Path, stable_id: str) -> Path:
    """An empty bundle DIRECTORY, no manifest, no audio.

    ``candidate_stable_ids`` only lists directory names -- :func:`load_stem_bundle`
    is what actually validates a bundle, and the reserved / has-words guards
    both short-circuit BEFORE this module ever calls it. A test that only
    exercises one of those two guards gets a real green result today, with no
    dependency on ffmpeg or PR #2593's MP3 loader, by using this instead of
    :func:`_write_bundle`.
    """
    bundle_dir = root / stable_id
    bundle_dir.mkdir(parents=True)
    return bundle_dir


def _mutate_manifest_model_version(bundle_dir: Path, new_version: str) -> None:
    manifest_path = bundle_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["model"]["version"] = new_version
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")


def _rewrite_part_same_duration(bundle_dir: Path, part: str, *, duration_s: float, sr: int) -> None:
    """Same-duration re-render with new PCM; mtime held so only content_fp moves identity."""
    n_frames = int(duration_s * sr)
    path = bundle_dir / f"{part}.wav"
    mtime_before_ns = path.stat().st_mtime_ns
    # Reprocessed silence is not byte-identical to the fixture silence (marker samples).
    frame = b"\x01\x00"
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sr)
        wav_file.writeframes(frame * n_frames)
    os.utime(path, ns=(mtime_before_ns, mtime_before_ns))
    assert path.stat().st_mtime_ns == mtime_before_ns


def _seed_matching_cache(data_dir: Path, stable_id: str, bundle: StemBundle, *, coverage_pct: float) -> None:
    cache_path = vcache.cache_path(data_dir, stable_id)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": coverage_pct,
                "duration_s": library_verdicts._bundle_duration_s(bundle),
                "params": {
                    "derived_from_stems": True,
                    "bundle_layout": bundle.layout,
                    "bundle_stem_sha256": vfrom_stems.bundle_stem_identity(bundle),
                    "bundle_generation_marks": vfrom_stems.generation_marks_record(bundle),
                },
            }
        ),
        encoding="utf-8",
    )
