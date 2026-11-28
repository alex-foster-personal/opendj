"""Derive vocal-cache regions from an existing 4-stem bundle (no demucs).

One demucs pass already produced ``vocals`` + accompaniment stems. Region
detection is only RMS ratio + hysteresis on those files, so a stem bundle
with no vocal-cache entry can be filled for free on CPU.

Used by ``python -m apps.vocals from-stems``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.util
import os
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from stat import S_IFMT, S_ISREG
from types import ModuleType
from typing import Any

import numpy as np

from apps.stems.artifacts import (
    StemArtifactError,
    StemBundle,
    StemBundleNotFoundError,
    load_stem_bundle,
)
from apps.shared.cheap_content_fp import content_fp_from_path
from apps.stems.bundle_lock import held_for_read
from apps.vocals import attempts as vattempts
from apps.vocals import cache as vcache

_WORKER_PATH: Path = (
    Path(__file__).resolve().parents[2] / "scripts" / "vocal_region_worker.py"
)
_worker: ModuleType | None = None


def _worker_mod() -> ModuleType:
    """Load the PEP 723 worker's pure maths without pulling torch."""
    global _worker
    if _worker is not None:
        return _worker
    spec = importlib.util.spec_from_file_location("vocal_region_worker", _WORKER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load worker module from {_WORKER_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _worker = mod
    return mod


def bundle_stem_identity(bundle: StemBundle) -> str:
    """sha256 identity of the GENERATED STEMS themselves: manifest.json's own
    bytes (model name/version, layout, source provenance, the part->file
    mapping) plus each part file's ``(part, filename, size, mtime_ns)`` from
    a ``stat()`` call, plus a cheap ``content_fp`` (blake2b over size and the
    first and last 64 KiB) when a coarse filesystem clock leaves size and
    mtime_ns unchanged across a real re-render.

    Distinct from ``bundle.manifest.source.sha256``, which identifies only
    the ORIGINAL track and stays fixed across every re-separation of it: a
    new demucs model, a new model version, changed separation parameters, or
    a single repaired/re-rendered part all leave ``source.sha256``
    unchanged, so a caller that keys freshness or cache-reuse on it alone
    (see :mod:`apps.lyrics.library_verdicts`) can silently keep trusting a
    verdict or a cached coverage number computed from stems that no longer
    exist on disk. This identity changes whenever any of those does.

    Deliberately not a full-file hash: ``content_fp`` samples at most 128 KiB
    per part so library scans stay cheap. Accepted caveat: a change confined
    to the unsampled middle of a part larger than 128 KiB can collide (same
    rule as ``apps.vocals.cache.audio_signature``). A part merely touched or
    copied without its content or mtime changing may force a harmless
    recompute when mtime does move.
    """
    manifest_path = next(iter(bundle.files.values())).parent / "manifest.json"
    hasher = hashlib.sha256(manifest_path.read_bytes())
    for part in bundle.parts:
        file_path = bundle.files[part]
        hasher.update(_part_identity(part, file_path, file_path.stat()).encode())
    return hasher.hexdigest()


def _part_identity(part: str, file_path: Path, info: os.stat_result) -> str:
    """What one part adds to :func:`bundle_stem_identity`: stat and ``content_fp`` of a regular file, else its type alone.

    Opening a FIFO with no writer blocks forever, and a FIFO's size and mtime
    move with every write through it without the part having been replaced,
    so a part that is not a regular file is never opened and its size and
    mtime are not read: it contributes ``not-a-regular-file:<type bits>``,
    which no regular part's line can equal, so a part swapped to or from a
    non-regular file still moves the identity. ``info`` comes from
    ``Path.stat()``, which follows symlinks, so a symlink to a regular part
    is fingerprinted as before.
    """
    if not S_ISREG(info.st_mode):
        return f"\0{part}:{file_path.name}:not-a-regular-file:{S_IFMT(info.st_mode):o}"
    content_fp = content_fp_from_path(file_path, size=info.st_size)
    return f"\0{part}:{file_path.name}:{info.st_size}:{info.st_mtime_ns}\0{part}:content_fp:{content_fp}"


#: Decodes :func:`write_from_bundle` makes of a bundle that keeps being
#: replaced under it before it reports the track as failed.
GENERATION_ATTEMPTS: int = 3


class BundleChangedError(RuntimeError):
    """The bundle was replaced while its parts were being decoded."""


def _generation_marks(bundle: StemBundle) -> tuple[tuple[int, ...], ...]:
    """The bundle directory's (device, inode, ctime) and each part's (device, inode).

    Every swap renames a whole directory in or out, which moves the
    directory's ctime even when the one swapped back is the original (a
    rollback A -> B -> A), and puts new part inodes at the canonical paths;
    the identity alone, sizes and mtimes, comes back unchanged after such a
    round trip (Sol on #6820). Part ctimes are left out: pinning a part
    with a hard link (apps.stems.stem_waveform) moves them without changing
    a byte.
    """
    directories = {path.parent for path in bundle.files.values()}
    marks: list[tuple[int, ...]] = []
    for directory in sorted(directories):
        stat = directory.stat()
        marks.append((stat.st_dev, stat.st_ino, stat.st_ctime_ns))
    for part in sorted(bundle.files):
        stat = bundle.files[part].stat()
        marks.append((stat.st_dev, stat.st_ino))
    return tuple(marks)


def generation_marks_record(bundle: StemBundle) -> list[list[int]]:
    """:func:`_generation_marks` as JSON lists, the form a vocal-cache entry records.

    A cache entry stands in for a decode only while the bundle on disk is the
    generation it was decoded from, and :func:`bundle_stem_identity` alone
    cannot tell a same-codec republish on a coarse clock from its predecessor
    (Codex on #6821). Device and inode numbers are local to one machine, so
    an entry carried to another never matches there and is recomputed.
    """
    return [list(mark) for mark in _generation_marks(bundle)]


def _generation_held(bundle: StemBundle) -> tuple[str, tuple[tuple[int, ...], ...]] | None:
    """``bundle``'s identity and generation marks on disk now; None once it is gone. Call under its lock."""
    try:
        return bundle_stem_identity(bundle), _generation_marks(bundle)
    except OSError:
        return None


def _generation_now(data_dir: Path, stable_id: str, bundle: StemBundle) -> tuple[str, tuple[tuple[int, ...], ...]] | None:
    """``bundle``'s identity and generation marks on disk now, under its lock; None once it is gone."""
    with held_for_read(data_dir, stable_id):
        return _generation_held(bundle)


def _pin_generation(
    data_dir: Path, stable_id: str, bundle: StemBundle, identity: str
) -> tuple[Path | None, StemBundle, tuple[str, tuple[tuple[int, ...], ...]], dict[str, Any] | None]:
    """Under the lock: prove ``bundle`` is at ``identity``, record its marks, and pin its parts.

    Returns the pin directory, the bundle to decode (its parts' links), the
    identity and marks the pinned decode re-checks, and None. When the parts
    could not be linked it decodes them there, still under the lock, and
    returns no pin directory and that result (Codex P1 on #6821).
    """
    from apps.stems.stem_waveform import pin_files

    with held_for_read(data_dir, stable_id):
        try:
            before = bundle_stem_identity(bundle), _generation_marks(bundle)
        except OSError as exc:
            raise BundleChangedError(f"stem bundle for {stable_id!r} was replaced before its decode") from exc
        if before[0] != identity:
            raise BundleChangedError(f"stem bundle for {stable_id!r} was replaced before its decode")
        parts = sorted(bundle.files)
        scratch, pinned = pin_files([bundle.files[part] for part in parts])
        if scratch is None:
            return None, bundle, before, derive_worker_result(bundle, identity=before[0])
    files = {part: pinned[bundle.files[part]] for part in parts}
    return scratch, dataclasses.replace(bundle, files=files), before, None


def derive_from_generation(
    data_dir: Path,
    stable_id: str,
    bundle: StemBundle,
    identity: str,
    publish: Callable[[dict[str, Any]], Any] | None = None,
) -> Any:
    """Decode ``bundle`` outside its lock, proving every part came from ``identity``.

    The parts are decoded one after another, so a swap landing between two
    of them would mix generations (Codex on #6820). Holding the bundle lock
    for the whole decode prevented that, but made every hydrate and publish
    of an id sharing its stripe wait out the decode (Codex on #6821). So
    under the lock the bundle must still be at ``identity``
    (:func:`bundle_stem_identity`, taken by the caller), and every part is
    hard-linked into a pin directory (``stem_waveform.pin_files``); the
    decode reads the links without the lock. A swap renames the canonical
    paths away, but each link keeps naming the inode the lock saw, so the
    decode reads that generation and no other, even one swapped out and
    back with the same identity on a platform whose change time cannot tell
    (Windows reports the creation time; Codex on #6820). Where the parts
    cannot be linked (a volume without hard links, such as exFAT), the decode
    holds the lock, as it did before pinning: the marks alone cannot keep a
    swap out and back from mixing two generations there (Codex P1 on #6821).

    After a pinned decode the generation marks (:func:`_generation_marks`)
    are compared under the lock: different, a newer generation has landed
    and the result is discarded with :class:`BundleChangedError`, so the
    caller decodes that one. A round trip back to the same generation that
    the marks cannot see leaves that generation's own result, which is
    still current. A decode that fails on a bundle still at that generation
    raises its own error.

    ``publish``, when given, is called with the result under the same lock
    hold as that last check, and its return value is returned: a writer that
    replaced the bundle after the check and before a separate publish would
    leave a vocal-cache entry naming the old generation for the new stems,
    which readers validate by source audio alone (Codex P1 on #6820). A
    decode that ran under the lock (no hard links) is checked the same way.
    """
    from apps.stems.stem_waveform import remove_waveform_pins

    scratch, source, before, unpinned = _pin_generation(data_dir, stable_id, bundle, identity)
    if unpinned is not None:
        result = unpinned    # decoded under the lock: nothing could be pinned
    else:
        try:
            result = derive_worker_result(source, identity=before[0])
        except Exception as exc:
            if _generation_now(data_dir, stable_id, bundle) != before:
                raise BundleChangedError(f"stem bundle for {stable_id!r} was replaced mid-decode") from exc
            raise
        finally:
            if scratch is not None:
                remove_waveform_pins(scratch)
    with held_for_read(data_dir, stable_id):
        if _generation_held(bundle) != before:
            raise BundleChangedError(f"stem bundle for {stable_id!r} was replaced mid-decode")
        stamped = _stamped(result, before)
        return stamped if publish is None else publish(stamped)


def _stamped(result: dict[str, Any], generation: tuple[str, tuple[tuple[int, ...], ...]]) -> dict[str, Any]:
    """``result`` with the generation marks its decode was proven against, for the cache entry."""
    params = {**result["params"], "bundle_generation_marks": [list(mark) for mark in generation[1]]}
    return {**result, "params": params}


def stems_dir(data_dir: Path) -> Path:
    return data_dir / "state" / "stems"


def loadable_bundle_ids(
    stable_ids: Iterable[str],
    *,
    stems_dir: Path,
    roots: Sequence[Path] | None = None,
) -> set[str]:
    """``stable_ids`` that currently have a loadable bundle. Probe only these ids."""
    out: set[str] = set()
    for sid in stable_ids:
        try:
            load_stem_bundle(sid, stems_dir=stems_dir, roots=roots)
        except (StemBundleNotFoundError, StemArtifactError):
            continue
        out.add(sid)
    return out


def list_bundle_ids(root: Path) -> list[str]:
    """stable_ids with a loadable stem bundle, sorted."""
    if not root.is_dir():
        return []
    out: list[str] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        try:
            load_stem_bundle(child.name, stems_dir=root)
        except Exception:
            continue
        out.append(child.name)
    return out


def _read_mono(path: Path) -> tuple[np.ndarray, int]:
    """Mono float32 + sample rate. Fail fast on empty / unreadable audio.

    soundfile is lazy-imported: it ships only in the ``analysis`` extra, and a
    module-level import here would make that extra a hard base requirement for
    ``python -m apps.vocals`` and for collecting ``tests/vocals/`` at all
    (apps/vocals/cli.py imports this module at module level). Same pattern as
    scripts/vocal_region_worker.py and scripts/stem_bundle_worker.py.
    """
    import soundfile as sf

    data, sr = sf.read(str(path), always_2d=True, dtype="float32")
    if data.size == 0:
        raise RuntimeError(f"empty stem audio: {path}")
    if sr <= 0:
        raise RuntimeError(f"non-positive sample rate in {path}: {sr}")
    return data.mean(axis=1), int(sr)


def _rms_envelope(mono: np.ndarray, sr: int, hop_s: float) -> list[float]:
    hop = int(sr * hop_s)
    if hop <= 0:
        raise RuntimeError(f"hop frames <= 0 (sr={sr}, hop_s={hop_s})")
    n = len(mono) // hop
    if n == 0:
        raise RuntimeError(f"audio shorter than one hop ({hop} frames @ {sr} Hz)")
    framed = mono[: n * hop].reshape(n, hop)
    # Contract the two views directly instead of materialising ``framed *
    # framed``.  On a real 7m19s, 44.1kHz library track this reduced the hot
    # path's median from 5.9ms to 5.1ms and its Python-tracked peak temporary
    # from 77.6MB to 0.1MB.  A Numba trial was slower single-threaded and its
    # 2.27s cold JIT cost dominates this per-track operation.
    power = np.einsum("ij,ij->i", framed, framed, optimize=False) / hop
    return np.sqrt(power).astype(np.float64).tolist()


def derive_worker_result(bundle: StemBundle, *, identity: str | None = None) -> dict[str, Any]:
    """Build a vocal-cache worker-result dict from a validated stem bundle.

    ``identity`` is the bundle's :func:`bundle_stem_identity` when the
    caller already proved it, as :func:`derive_from_generation` does for a
    bundle whose parts are read through pin links (no manifest beside them).
    """
    w = _worker_mod()
    hop_s = float(w.HOP_S)
    monos: dict[str, np.ndarray] = {}
    sr: int | None = None
    for part in bundle.parts:
        mono, part_sr = _read_mono(bundle.files[part])
        if sr is None:
            sr = part_sr
        elif part_sr != sr:
            raise RuntimeError(f"stem sample-rate mismatch: {part}={part_sr} vs {sr}")
        monos[part] = mono
    assert sr is not None
    n = min(len(m) for m in monos.values())
    if n <= 0:
        raise RuntimeError("stem parts have zero overlapping frames")
    vocals = monos["vocals"][:n]
    mix = sum(monos[p][:n] for p in bundle.parts)

    t0 = time.perf_counter()
    v_env = _rms_envelope(vocals, sr, hop_s)
    m_env = _rms_envelope(mix, sr, hop_s)
    k = min(len(v_env), len(m_env))
    ratio = w.ratio_envelope(v_env[:k], m_env[:k], hop_s)
    duration_s = n / float(sr)
    payload = w.regions_payload(ratio, duration_s=duration_s, hop_s=hop_s)
    on_ratio = float(payload.pop("on_ratio"))
    off_ratio = float(payload.pop("off_ratio"))
    thresholds_adapted = bool(payload.pop("thresholds_adapted"))
    derive_s = time.perf_counter() - t0

    model_name = bundle.manifest.model.name
    return {
        "schema": vcache.VOCAL_CACHE_SCHEMA,
        "source": vcache.VOCAL_CACHE_SOURCE,
        "duration_s": round(duration_s, 3),
        "device": "from-stems",
        "source_sample_rate": sr,
        "analysis_sample_rate": sr,
        "params": {
            "model": model_name,
            "hop_s": hop_s,
            "on_ratio": on_ratio,
            "off_ratio": off_ratio,
            "thresholds_adapted": thresholds_adapted,
            "merge_gap_s": float(w.MERGE_GAP_S),
            "min_region_s": float(w.MIN_REGION_S),
            "confidence_gain": float(w.CONFIDENCE_GAIN),
            "derived_from_stems": True,
            # Identity of the bundle GENERATION these regions were derived
            # from -- distinct from ``duration_s`` above, which a replaced
            # bundle can trivially match by chance. ``bundle_stem_sha256`` is
            # keyed on the GENERATED STEMS (see bundle_stem_identity), not
            # merely the source track, so a re-separation with a new model,
            # version, or a repaired part is caught too, not only a fully
            # replaced bundle. A reader that trusts this cache entry as a
            # stand-in for a fresh decode (see
            # apps.lyrics.library_verdicts._cached_coverage_pct) must require
            # both fields to match the ON-DISK bundle, not just duration.
            "bundle_layout": bundle.layout,
            "bundle_stem_sha256": bundle_stem_identity(bundle) if identity is None else identity,
        },
        "timings": {"derive_s": round(derive_s, 3)},
        **payload,
    }


def write_from_bundle(
    data_dir: Path,
    stable_id: str,
    audio_path: Path,
    *,
    stems_root: Path | None = None,
    stem_roots: Sequence[Path] | None = None,
) -> dict[str, Any]:
    """Derive regions from stems and publish a vocal-cache entry.

    A published entry supersedes the track's failed-attempt record, so the
    record is cleared here. A request refused for a missing bundle is not an
    attempt and leaves it alone.
    """
    if stems_root is not None and stem_roots is not None:
        raise ValueError("stems_root and stem_roots are mutually exclusive")
    root = stems_root if stems_root is not None else stems_dir(data_dir)
    for attempt in range(GENERATION_ATTEMPTS):
        with held_for_read(data_dir, stable_id):
            bundle = load_stem_bundle(stable_id, stems_dir=root, roots=stem_roots)
            identity = bundle_stem_identity(bundle)
        try:
            # Published under the lock that proves the generation it names
            # (Codex P1 on #6820).
            entry = derive_from_generation(
                data_dir,
                stable_id,
                bundle,
                identity,
                publish=lambda result: vcache.write_entry(vcache.cache_path(data_dir, stable_id), result, audio_path),
            )
            break
        except BundleChangedError:
            if attempt == GENERATION_ATTEMPTS - 1:
                raise
    vattempts.clear_failure(data_dir, stable_id)
    return entry
