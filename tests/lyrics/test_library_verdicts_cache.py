"""Vocal-cache identity guard cases for library verdict backfill (LYR-06).

Split from ``test_library_verdicts.py``: cache reuse/rejection, corrupt cache
failures, stale cache after bundle replacement, and readable-cache controls.
"""

from __future__ import annotations

import json
import os
import shutil

import pytest

from apps.lyrics import library_verdicts, store
from apps.vocals import cache as vcache
from apps.vocals import from_stems as vfrom_stems
from apps.webui.server.stem_artifacts import load_stem_bundle

from .conftest import seed_track
from .library_verdicts_test_support import (
    DURATION_S,
    _RUNNING_AS_ROOT,
    _seed_matching_cache,
    _stems_root,
    _write_bundle,
    _write_wav_bundle,
    requires_ffmpeg,
    requires_mp3_loader,
)


# -----------------------------------------------------------------------------
# vocal-cache identity guard: fast, stdlib-only (no ffmpeg / no soundfile),
# so these run in every environment including this repo's dev-only venv.
# -----------------------------------------------------------------------------
def test_cached_coverage_pct_reuses_a_matching_bundle_identity(data_dir) -> None:
    """A cache entry stamped with THIS bundle's own layout + source hash is
    the shape the coverage-reuse fast path is allowed to serve."""
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-match-001", source_sha256="1" * 64)
    bundle = load_stem_bundle("sid-cache-match-001", stems_dir=stems_root)
    cache_path = vcache.cache_path(data_dir, "sid-cache-match-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": 42.0,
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

    cached = library_verdicts._cached_coverage_pct(data_dir, "sid-cache-match-001", bundle)

    assert cached == 42.0


def test_cached_coverage_pct_rejects_a_replaced_bundle(data_dir) -> None:
    """P1 BLOCKING fix (Sol review, PR #2611, library_verdicts.py:189): a
    cache entry stamped for a DIFFERENT bundle generation, or carrying no
    identity at all (the shape every entry on disk has today, before this
    fix), must never be served -- even when its recorded duration happens
    to match the on-disk bundle."""
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-mismatch-001", source_sha256="2" * 64)
    bundle = load_stem_bundle("sid-cache-mismatch-001", stems_dir=stems_root)
    duration_s = library_verdicts._bundle_duration_s(bundle)
    cache_path = vcache.cache_path(data_dir, "sid-cache-mismatch-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    # Case 1: identity fields present, but for a DIFFERENT stem generation --
    # the exact "same duration, replaced/re-separated bundle" scenario the
    # review names. A real prior identity is 64 hex chars, just not THIS one.
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": 77.0,
                "duration_s": duration_s,
                "params": {
                    "derived_from_stems": True,
                    "bundle_layout": bundle.layout,
                    "bundle_stem_sha256": "1" * 64,  # a PRIOR generation's identity
                },
            }
        ),
        encoding="utf-8",
    )
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-mismatch-001", bundle) is None

    # Case 2: legacy entry, no identity fields at all -- duration matches,
    # nothing else does.
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": 77.0,
                "duration_s": duration_s,
                "params": {"derived_from_stems": True},
            }
        ),
        encoding="utf-8",
    )
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-mismatch-001", bundle) is None


def test_cached_coverage_pct_rejects_a_lookalike_generation(data_dir) -> None:
    """[if] a republish repeats the manifest, names, sizes and mtimes of the cached generation [then] its cache entry is not reused, [else stop].

    A same-codec republish on a coarse-timestamp volume (FAT, HFS+) can do
    exactly that, so ``bundle_stem_identity`` matches and the old coverage was
    served for new stems without a decode (Codex on #6821). The lookalike is
    a real directory swapped in, as a publish does. Control: the entry for
    the generation on disk is reused.

    MUTATION TARGET: drop the ``bundle_generation_marks`` comparison.
    """
    import shutil

    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-lookalike-001", source_sha256="7" * 64)
    bundle = load_stem_bundle("sid-cache-lookalike-001", stems_dir=stems_root)
    _seed_matching_cache(data_dir, "sid-cache-lookalike-001", bundle, coverage_pct=33.0)
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-lookalike-001", bundle) == 33.0

    live = stems_root / "sid-cache-lookalike-001"
    staged = data_dir / "staged-lookalike"
    shutil.copytree(live, staged, copy_function=shutil.copy2)
    shutil.rmtree(live)
    staged.rename(live)
    republished = load_stem_bundle("sid-cache-lookalike-001", stems_dir=stems_root)
    assert vfrom_stems.bundle_stem_identity(republished) == vfrom_stems.bundle_stem_identity(bundle), (
        "precondition: the identity cannot tell the republish apart"
    )

    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-lookalike-001", republished) is None


@pytest.mark.parametrize("linkable", [True, False], ids=["pinned", "no-hard-links"])
def test_a_derived_result_records_the_generation_it_was_decoded_from(data_dir, monkeypatch, linkable: bool) -> None:
    """[if] a decode is proven against a generation [then] its vocal-cache params name that generation's marks, [else stop].

    Without them no entry could ever pass the reuse check above. Runs the
    real decode on a real WAV bundle, pinned, and as on a volume without
    hard links, where the pin is the one dependency doubled (it reports that
    nothing could be linked, as ``pin_files`` does on exFAT).

    MUTATION TARGET: return either path's result without ``_stamped``.
    """
    if not linkable:
        from apps.stems import stem_waveform

        monkeypatch.setattr(stem_waveform, "pin_files", lambda _inputs: (None, {}))
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-stamp-001", source_sha256="8" * 64)
    bundle = load_stem_bundle("sid-stamp-001", stems_dir=stems_root)
    identity = vfrom_stems.bundle_stem_identity(bundle)

    result = vfrom_stems.derive_from_generation(data_dir, "sid-stamp-001", bundle, identity)

    assert result["params"]["bundle_generation_marks"] == vfrom_stems.generation_marks_record(bundle)
    assert result["params"]["bundle_stem_sha256"] == identity


def test_cached_coverage_pct_rejects_non_finite_and_out_of_range_values(data_dir) -> None:
    """P1 BLOCKING fix (Sol follow-up review, PR #2611, library_verdicts.py:210):
    ``json.loads`` happily parses ``NaN``/``Infinity`` (valid JS, invalid
    JSON) as Python floats that pass a bare ``isinstance(x, (int, float))``
    check, and a NaN ``duration_s`` would then pass the tolerance comparison
    too, since every comparison against NaN is False. A corrupt or malicious
    cache entry must fall through to a real derive, exactly like a missing
    or unreadable one -- never render as a trusted coverage number."""
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-nonfinite-001", source_sha256="6" * 64)
    bundle = load_stem_bundle("sid-cache-nonfinite-001", stems_dir=stems_root)
    identity = vfrom_stems.bundle_stem_identity(bundle)
    marks = vfrom_stems.generation_marks_record(bundle)
    cache_path = vcache.cache_path(data_dir, "sid-cache-nonfinite-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    def _entry(coverage_pct, duration_s) -> str:
        # json.dumps refuses NaN/Infinity by default -- the malformed cache
        # entries this test defends against are written the same way a
        # corrupt or malicious producer would: hand-built JSON text, not
        # Python's own serializer objecting on their behalf.
        return (
            f'{{"schema": {vcache.VOCAL_CACHE_SCHEMA}, "coverage_pct": {coverage_pct}, '
            f'"duration_s": {duration_s}, "params": {{"derived_from_stems": true, '
            f'"bundle_layout": "{bundle.layout}", "bundle_stem_sha256": "{identity}", '
            f'"bundle_generation_marks": {json.dumps(marks)}}}}}'
        )

    real_duration = library_verdicts._bundle_duration_s(bundle)

    # NaN coverage_pct (duration otherwise valid and matching).
    cache_path.write_text(_entry("NaN", real_duration), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) is None

    # Infinity duration_s (coverage_pct otherwise valid).
    cache_path.write_text(_entry(10.0, "Infinity"), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) is None

    # -Infinity duration_s too.
    cache_path.write_text(_entry(10.0, "-Infinity"), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) is None

    # coverage_pct out of the valid [0, 100] range, otherwise well-formed.
    cache_path.write_text(_entry(150.0, real_duration), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) is None

    # A negative coverage_pct is equally out of range.
    cache_path.write_text(_entry(-1.0, real_duration), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) is None

    # duration_s <= 0 is nonsensical for a real bundle.
    cache_path.write_text(_entry(10.0, 0), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) is None

    # Opposite-direction control: a fully valid, finite, in-range entry
    # (identical shape to the rejected ones above, minus the defect) is
    # still reused.
    cache_path.write_text(_entry(10.0, real_duration), encoding="utf-8")
    assert library_verdicts._cached_coverage_pct(data_dir, "sid-cache-nonfinite-001", bundle) == 10.0


def test_cached_coverage_pct_raises_on_a_present_but_corrupt_cache_entry(data_dir) -> None:
    """P1 BLOCKING fix (Sol review round 4, PR #2611, library_verdicts.py:227):
    a MISSING cache file and a PRESENT-but-unreadable one were folded into
    the same ``None`` return, so a corrupt cache file was silently treated
    as "no cache" and the caller derived fresh coverage and reported the
    track as successfully processed -- masking a real filesystem/corruption
    fault from the operator, against the project's fail-fast rule. A
    present file that fails to parse as JSON must raise, not return None."""
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-corrupt-001", source_sha256="b" * 64)
    bundle = load_stem_bundle("sid-cache-corrupt-001", stems_dir=stems_root)
    cache_path = vcache.cache_path(data_dir, "sid-cache-corrupt-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("{this is not valid json", encoding="utf-8")

    with pytest.raises(RuntimeError, match="not valid JSON"):
        library_verdicts._cached_coverage_pct(data_dir, "sid-cache-corrupt-001", bundle)


@pytest.mark.skipif(
    _RUNNING_AS_ROOT,
    reason="root bypasses filesystem permission checks; mode 000 cannot produce a real permission failure under root",
)
def test_cached_coverage_pct_raises_on_a_permission_denied_cache_file(data_dir) -> None:
    """P1 BLOCKING fix (Sol review round 5, PR #2611): the round-4 test for
    this code path monkeypatched ``Path.read_text`` to synthesize an
    ``OSError``, which this project's no-mocks test contract forbids -- the
    unreadable-cache behavior must be validated against a REAL production
    failure, not a simulated one. ``os.chmod(0o000)`` on a real file this
    (non-root) process then genuinely cannot read produces that failure for
    real: the kernel itself refuses the read, raising a real ``OSError``."""
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-denied-001", source_sha256="c" * 64)
    bundle = load_stem_bundle("sid-cache-denied-001", stems_dir=stems_root)
    cache_path = vcache.cache_path(data_dir, "sid-cache-denied-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("{}", encoding="utf-8")
    cache_path.chmod(0o000)
    try:
        with pytest.raises(RuntimeError, match="could not be read"):
            library_verdicts._cached_coverage_pct(data_dir, "sid-cache-denied-001", bundle)
    finally:
        # Restore read/write so pytest's tmp_path teardown can remove it.
        cache_path.chmod(0o644)


def test_cached_coverage_pct_raises_when_a_directory_sits_at_the_cache_path(
    data_dir,
) -> None:
    """Sibling real fixture for the same code path (Sol review round 5,
    PR #2611): a DIRECTORY where a cache file is expected also produces a
    genuine, unmocked ``OSError`` (``IsADirectoryError``) when actually
    read -- distinct from a genuinely MISSING path, which is why the
    "nothing here" guard checks :meth:`Path.exists` rather than
    :meth:`Path.is_file` (see ``_cached_coverage_pct``'s docstring)."""
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-isdir-001", source_sha256="0" * 64)
    bundle = load_stem_bundle("sid-cache-isdir-001", stems_dir=stems_root)
    cache_path = vcache.cache_path(data_dir, "sid-cache-isdir-001")
    cache_path.mkdir(parents=True, exist_ok=True)  # a REAL directory, not a file

    with pytest.raises(RuntimeError, match="could not be read"):
        library_verdicts._cached_coverage_pct(data_dir, "sid-cache-isdir-001", bundle)


def test_backfill_reports_a_corrupt_cache_entry_as_a_failure_not_a_miss(conn, data_dir) -> None:
    """End-to-end control, proving the PRESENCE of the good thing per the
    project's verification rule: the backfill itself must surface a
    present-but-corrupt cache entry as a FAILURE line an operator can see,
    never silently re-derive and report the track as successfully
    processed."""
    seed_track(conn, "sid-cache-corrupt-backfill-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-corrupt-backfill-001", source_sha256="d" * 64)
    cache_path = vcache.cache_path(data_dir, "sid-cache-corrupt-backfill-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("{this is not valid json", encoding="utf-8")

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert "sid-cache-corrupt-backfill-001" in report.failed
    assert "not valid JSON" in report.failed["sid-cache-corrupt-backfill-001"]
    assert store.get_verdict(conn, "sid-cache-corrupt-backfill-001") is None


@pytest.mark.skipif(
    _RUNNING_AS_ROOT,
    reason="root bypasses filesystem permission checks; mode 000 cannot produce a real permission failure under root",
)
def test_backfill_reports_a_permission_denied_cache_file_as_a_failure(conn, data_dir) -> None:
    """End-to-end control for the permission-denied unit test above: the
    backfill itself must surface it as a FAILURE, not a silent re-derive."""
    seed_track(conn, "sid-cache-denied-backfill-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-denied-backfill-001", source_sha256="1" * 64)
    cache_path = vcache.cache_path(data_dir, "sid-cache-denied-backfill-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text("{}", encoding="utf-8")
    cache_path.chmod(0o000)
    try:
        report = library_verdicts.backfill_verdicts(
            conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
        )
    finally:
        cache_path.chmod(0o644)

    assert report.processed == ()
    assert "sid-cache-denied-backfill-001" in report.failed
    assert "could not be read" in report.failed["sid-cache-denied-backfill-001"]
    assert store.get_verdict(conn, "sid-cache-denied-backfill-001") is None


def test_backfill_reports_a_directory_at_the_cache_path_as_a_failure(conn, data_dir) -> None:
    """End-to-end control for the directory-at-path unit test above: the
    backfill itself must surface it as a FAILURE, not a silent re-derive."""
    seed_track(conn, "sid-cache-isdir-backfill-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-isdir-backfill-001", source_sha256="2" * 64)
    cache_path = vcache.cache_path(data_dir, "sid-cache-isdir-backfill-001")
    cache_path.mkdir(parents=True, exist_ok=True)

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert "sid-cache-isdir-backfill-001" in report.failed
    assert "could not be read" in report.failed["sid-cache-isdir-backfill-001"]
    assert store.get_verdict(conn, "sid-cache-isdir-backfill-001") is None


def test_backfill_reuses_a_readable_cache_entry_as_the_opposite_direction_control(conn, data_dir) -> None:
    """Opposite-direction control for the two tests above: a present,
    READABLE, compatible cache entry must still be reused and processed
    normally -- the fix must not turn every cache hit into a failure."""
    seed_track(conn, "sid-cache-readable-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-cache-readable-001", source_sha256="e" * 64)
    bundle = load_stem_bundle("sid-cache-readable-001", stems_dir=stems_root)
    cache_path = vcache.cache_path(data_dir, "sid-cache-readable-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": 5.0,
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

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.failed == {}
    assert report.processed == ("sid-cache-readable-001",)
    assert report.reused_cache == ("sid-cache-readable-001",)
    verdict = store.get_verdict(conn, "sid-cache-readable-001")
    assert verdict is not None
    assert verdict.coverage_pct == 5.0


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_stale_vocal_cache_from_a_replaced_bundle_is_not_reused(conn, data_dir) -> None:
    """A vocal-cache entry computed for a PRIOR bundle generation (same
    on-disk duration, no bundle-identity link) must never be served for a
    REPLACED bundle -- see apps/lyrics/library_verdicts.py:_cached_coverage_pct.

    Sol review, PR #2611, apps/lyrics/library_verdicts.py:189: "A cache entry
    is accepted solely by stable ID and duration, so replacing a bundle with
    a new source.sha256 but the same duration reuses coverage calculated
    from the old stems."
    """
    seed_track(conn, "sid-cache-stale-001")
    stems_root = _stems_root(data_dir)

    # Generation 1: loud vocal, real high coverage. Simulates a vocal-cache
    # entry a prior ``python -m apps.vocals from-stems`` run left on disk --
    # legacy shape, no bundle-identity fields at all.
    _write_bundle(stems_root, "sid-cache-stale-001", vocal_loud=True, source_sha256="1" * 64)
    cache_path = vcache.cache_path(data_dir, "sid-cache-stale-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": 90.0,
                "duration_s": DURATION_S,
                "params": {"derived_from_stems": True},
            }
        ),
        encoding="utf-8",
    )

    # Generation 2 REPLACES it before this backfill ever runs: same duration,
    # opposite (silent) vocal content, a new source hash.
    shutil.rmtree(stems_root / "sid-cache-stale-001")
    _write_bundle(stems_root, "sid-cache-stale-001", vocal_loud=False, source_sha256="2" * 64)

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ("sid-cache-stale-001",)
    assert "sid-cache-stale-001" not in report.reused_cache, (
        "cache entry carries no bundle identity -- must recompute, not reuse"
    )
    verdict = store.get_verdict(conn, "sid-cache-stale-001")
    assert verdict is not None
    assert verdict.verdict == "no-lyrics", "stale generation-1 cache must not mask generation 2"
