"""Bundle identity freshness cases for library verdict backfill (LYR-06).

Split from ``test_library_verdicts.py``: model-version and part-file changes,
unchanged-bundle skip, and bundle_stem_identity mtime collision guard.
"""

from __future__ import annotations

import pytest

from apps.lyrics import library_verdicts, store
from apps.vocals import from_stems as vfrom_stems
from apps.webui.server.stem_artifacts import load_stem_bundle

from .conftest import seed_track
from .library_verdicts_test_support import (
    _mutate_manifest_model_version,
    _rewrite_part_same_duration,
    _seed_matching_cache,
    _stems_root,
    _write_wav_bundle,
)

# -----------------------------------------------------------------------------
# freshness key: the STEMS' own identity, not merely the source track's.
# Fast, stdlib-only (a WAV bundle + a matching vocal-cache entry per
# generation avoids both ffmpeg and a real soundfile decode).
# -----------------------------------------------------------------------------


def test_freshness_recomputes_after_a_model_version_change(conn, data_dir) -> None:
    """P1 BLOCKING fix (Sol follow-up review, PR #2611, library_verdicts.py:171):
    the freshness key used to be ``bundle.manifest.source.sha256`` alone,
    which identifies only the ORIGINAL track -- a re-separation with a
    different model/version for the SAME source left it unchanged, so the
    old verdict was silently skipped forever. ``_bundle_source_label`` is now
    keyed on :func:`apps.vocals.from_stems.bundle_stem_identity`, which
    hashes ``manifest.json``'s own bytes (including ``model.version``) plus
    each part's stat -- so a manifest-only change, SAME source sha, forces a
    recompute."""
    seed_track(conn, "sid-fresh-model-001")
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-fresh-model-001", source_sha256="3" * 64)
    bundle_v1 = load_stem_bundle("sid-fresh-model-001", stems_dir=stems_root)
    # Captured BEFORE the mutation below: bundle_v1.files are just Paths, so
    # calling bundle_stem_identity(bundle_v1) AFTER mutating would stat the
    # very same, by-then-mutated files on disk and defeat this comparison.
    identity_v1 = vfrom_stems.bundle_stem_identity(bundle_v1)
    _seed_matching_cache(data_dir, "sid-fresh-model-001", bundle_v1, coverage_pct=10.0)

    first = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )
    assert first.processed == ("sid-fresh-model-001",)
    assert store.get_verdict(conn, "sid-fresh-model-001").coverage_pct == 10.0

    # Re-separate with a DIFFERENT model version, SAME source track.
    _mutate_manifest_model_version(bundle_dir, "4.0.2")
    bundle_v2 = load_stem_bundle("sid-fresh-model-001", stems_dir=stems_root)
    assert bundle_v2.manifest.source.sha256 == bundle_v1.manifest.source.sha256
    assert vfrom_stems.bundle_stem_identity(bundle_v2) != identity_v1
    _seed_matching_cache(data_dir, "sid-fresh-model-001", bundle_v2, coverage_pct=77.0)

    second = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert second.processed == ("sid-fresh-model-001",), (
        "a model-version re-separation must recompute, not skip as up-to-date"
    )
    assert store.get_verdict(conn, "sid-fresh-model-001").coverage_pct == 77.0


def test_bundle_stem_identity_moves_when_mtime_is_unchanged_after_a_part_rewrite(
    data_dir,
) -> None:
    """[if] a same-size part rewrite keeps mtime_ns fixed [then] bundle_stem_identity differs, [else stop]."""
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-fp-mtime-collision", source_sha256="f" * 64)
    before = vfrom_stems.bundle_stem_identity(load_stem_bundle("sid-fp-mtime-collision", stems_dir=stems_root))
    _rewrite_part_same_duration(bundle_dir, "vocals", duration_s=1.0, sr=8000)
    after = vfrom_stems.bundle_stem_identity(load_stem_bundle("sid-fp-mtime-collision", stems_dir=stems_root))
    assert before != after


def test_freshness_recomputes_after_a_part_file_change(conn, data_dir) -> None:
    """[if] a same-duration vocals repair leaves manifest bytes fixed [then] backfill recomputes, [else stop]."""
    seed_track(conn, "sid-fresh-part-001")
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-fresh-part-001", source_sha256="4" * 64)
    manifest_before = (bundle_dir / "manifest.json").read_bytes()
    bundle_v1 = load_stem_bundle("sid-fresh-part-001", stems_dir=stems_root)
    # Captured BEFORE the mutation below -- see the sibling model-version
    # test for why a post-mutation read of bundle_v1 would defeat this.
    identity_v1 = vfrom_stems.bundle_stem_identity(bundle_v1)
    _seed_matching_cache(data_dir, "sid-fresh-part-001", bundle_v1, coverage_pct=11.0)

    first = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )
    assert first.processed == ("sid-fresh-part-001",)

    # Repair ONE part (re-rendered, SAME duration so v1's exact per-part
    # frame-count alignment still holds); manifest.json bytes untouched.
    _rewrite_part_same_duration(bundle_dir, "vocals", duration_s=1.0, sr=8000)
    assert (bundle_dir / "manifest.json").read_bytes() == manifest_before
    bundle_v2 = load_stem_bundle("sid-fresh-part-001", stems_dir=stems_root)
    assert vfrom_stems.bundle_stem_identity(bundle_v2) != identity_v1
    _seed_matching_cache(data_dir, "sid-fresh-part-001", bundle_v2, coverage_pct=88.0)

    second = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert second.processed == ("sid-fresh-part-001",), "a repaired part must force a recompute, not skip as up-to-date"
    assert store.get_verdict(conn, "sid-fresh-part-001").coverage_pct == 88.0


def test_freshness_skips_an_unchanged_bundle(conn, data_dir) -> None:
    """[if] no bundle part or manifest changes between runs [then] backfill skips up-to-date, [else stop]."""
    seed_track(conn, "sid-fresh-unchanged-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-fresh-unchanged-001", source_sha256="5" * 64)
    bundle = load_stem_bundle("sid-fresh-unchanged-001", stems_dir=stems_root)
    _seed_matching_cache(data_dir, "sid-fresh-unchanged-001", bundle, coverage_pct=9.0)

    first = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )
    assert first.processed == ("sid-fresh-unchanged-001",)

    second = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert second.processed == ()
    assert second.skipped.get(library_verdicts.SKIP_UP_TO_DATE) == ("sid-fresh-unchanged-001",)
