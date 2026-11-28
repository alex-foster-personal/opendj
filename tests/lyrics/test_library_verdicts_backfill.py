"""Backfill orchestration cases for stem-coverage lyric_verdict (LYR-06).

Split from ``test_library_verdicts.py``: loud/silent bundles, guards (reserved,
override, has-words, other-source), corrupt bundles, rerun and replaced-bundle
freshness at the backfill layer.
"""

from __future__ import annotations

import json
import shutil

import pytest

from apps.lyrics import library_verdicts, store
from apps.webui.server.stem_artifacts import StemArtifactError, load_stem_bundle

from .conftest import seed_track
from .library_verdicts_test_support import (
    _stems_root,
    _write_bundle,
    _write_bundle_dir_stub,
    _write_corrupt_bundle,
    requires_ffmpeg,
    requires_mp3_loader,
)

# -----------------------------------------------------------------------------


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_backfill_writes_vocal_verdict_for_loud_vocal_bundle(conn, data_dir) -> None:
    seed_track(conn, "sid-loud-vocal-001")
    _write_bundle(_stems_root(data_dir), "sid-loud-vocal-001", vocal_loud=True)

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.failed == {}
    assert report.processed == ("sid-loud-vocal-001",)
    verdict = store.get_verdict(conn, "sid-loud-vocal-001")
    assert verdict is not None
    assert verdict.verdict == "vocal"
    assert verdict.coverage_pct is not None and verdict.coverage_pct > 25.0
    assert verdict.pipeline_version == library_verdicts.STEM_COVERAGE_PIPELINE_VERSION
    assert verdict.n_words is None and verdict.words_content_hash is None


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_backfill_writes_no_lyrics_verdict_for_silent_vocal_bundle(conn, data_dir) -> None:
    seed_track(conn, "sid-silent-vocal-001")
    _write_bundle(_stems_root(data_dir), "sid-silent-vocal-001", vocal_loud=False)

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.failed == {}
    verdict = store.get_verdict(conn, "sid-silent-vocal-001")
    assert verdict is not None
    assert verdict.verdict == "no-lyrics"
    assert verdict.coverage_pct is not None and verdict.coverage_pct <= 12.5


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_backfill_skips_a_human_override_and_reports_it(conn, data_dir) -> None:
    """P1 BLOCKING fix (Sol review round 4, PR #2611, library_verdicts.py:308):
    LYR-06's own acceptance criterion groups a human ``override`` with
    ``words_content_hash`` -- "the backfill never overwrites it, only
    fills/refreshes coverage-only rows". An overridden row is not a
    coverage-only row, so it must be excluded from a recompute ENTIRELY, not
    merely have ``override``/``override_note`` themselves survive underneath
    an otherwise-refreshed computed verdict."""
    seed_track(conn, "sid-override-001")
    _write_bundle(_stems_root(data_dir), "sid-override-001", vocal_loud=False)
    library_verdicts.backfill_verdicts(conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False)
    store.set_override(conn, stable_id="sid-override-001", override="vocal", note="I heard singing")
    original = store.get_verdict(conn, "sid-override-001")
    assert original is not None

    # A changed bundle would otherwise force a genuine recompute (new source
    # hash) -- the scenario that would clobber the computed fields under an
    # override if the guarantee ever broke.
    shutil.rmtree(_stems_root(data_dir) / "sid-override-001")
    _write_bundle(
        _stems_root(data_dir),
        "sid-override-001",
        vocal_loud=False,
        source_sha256="c" * 64,
    )
    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert report.skipped.get(library_verdicts.SKIP_HAS_OVERRIDE) == ("sid-override-001",)
    verdict = store.get_verdict(conn, "sid-override-001")
    assert verdict is not None
    assert verdict.verdict == original.verdict, "the computed value is frozen, not refreshed"
    assert verdict.coverage_pct == original.coverage_pct
    assert verdict.source == original.source
    assert verdict.pipeline_version == original.pipeline_version
    assert verdict.computed_at == original.computed_at
    assert verdict.override == "vocal"
    assert verdict.override_note == "I heard singing"
    assert verdict.effective == "vocal", "the override still wins"


def test_backfill_skips_a_reserved_track_and_reports_it(conn, data_dir) -> None:
    """No ffmpeg / MP3-loader dependency: the reserved guard fires before the
    bundle is ever loaded."""
    seed_track(conn, "sid-reserved-001")
    _write_bundle_dir_stub(_stems_root(data_dir), "sid-reserved-001")
    (data_dir / "state").mkdir(parents=True, exist_ok=True)
    (data_dir / "state" / library_verdicts.RESERVED_FILENAME).write_text(
        json.dumps({"tracks": [{"stable_id": "sid-reserved-001"}]}), encoding="utf-8"
    )

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert report.skipped.get(library_verdicts.SKIP_RESERVED) == ("sid-reserved-001",)
    assert store.get_verdict(conn, "sid-reserved-001") is None


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_include_reserved_flag_processes_a_reserved_track(conn, data_dir) -> None:
    seed_track(conn, "sid-reserved-002")
    _write_bundle(_stems_root(data_dir), "sid-reserved-002", vocal_loud=True)
    (data_dir / "state").mkdir(parents=True, exist_ok=True)
    (data_dir / "state" / library_verdicts.RESERVED_FILENAME).write_text(
        json.dumps({"tracks": [{"stable_id": "sid-reserved-002"}]}), encoding="utf-8"
    )

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=True
    )

    assert report.processed == ("sid-reserved-002",)
    assert store.get_verdict(conn, "sid-reserved-002") is not None


def test_backfill_reports_a_corrupt_bundle_as_a_failure(conn, data_dir) -> None:
    """No ffmpeg / MP3-loader dependency: the bundle is garbage on purpose,
    so this test is meaningful even before PR #2593 merges."""
    seed_track(conn, "sid-corrupt-001")
    _write_corrupt_bundle(_stems_root(data_dir), "sid-corrupt-001")

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert "sid-corrupt-001" in report.failed
    assert store.get_verdict(conn, "sid-corrupt-001") is None
    with pytest.raises(StemArtifactError):
        load_stem_bundle("sid-corrupt-001", stems_dir=_stems_root(data_dir))


def test_backfill_never_clobbers_word_level_data(conn, data_dir) -> None:
    """No ffmpeg / MP3-loader dependency: the has-words guard fires before
    the bundle is ever loaded."""
    seed_track(conn, "sid-has-words-001")
    _write_bundle_dir_stub(_stems_root(data_dir), "sid-has-words-001")
    digest = "d" * 64
    store.upsert_verdict(
        conn,
        stable_id="sid-has-words-001",
        verdict="vocal",
        coverage_pct=90.0,
        source="lrclib get",
        language_iso3="eng",
        n_words=42,
        n_lines=6,
        pct_witness_red=0.1,
        pipeline_version="2026.09.09-round3a",
        words_content_hash=digest,
        computed_at="2026-09-01T00:00:00.000000+00:00",
        resurrect=False,
    )

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert report.skipped.get(library_verdicts.SKIP_HAS_WORDS) == ("sid-has-words-001",)
    verdict = store.get_verdict(conn, "sid-has-words-001")
    assert verdict is not None
    assert verdict.n_words == 42
    assert verdict.words_content_hash == digest


def test_backfill_never_clobbers_an_overridden_row(conn, data_dir) -> None:
    """No ffmpeg / MP3-loader dependency: the has-override guard fires
    before the bundle is ever loaded, symmetric with
    ``test_backfill_never_clobbers_word_level_data`` above. P1 BLOCKING fix
    (Sol review round 4, PR #2611, library_verdicts.py:308)."""
    seed_track(conn, "sid-has-override-001")
    _write_bundle_dir_stub(_stems_root(data_dir), "sid-has-override-001")
    store.upsert_verdict(
        conn,
        stable_id="sid-has-override-001",
        verdict="no-lyrics",
        coverage_pct=3.0,
        source="stem-coverage:v1:" + "e" * 64,
        language_iso3=None,
        n_words=None,
        n_lines=None,
        pct_witness_red=None,
        pipeline_version=library_verdicts.STEM_COVERAGE_PIPELINE_VERSION,
        words_content_hash=None,
        computed_at="2026-09-01T00:00:00.000000+00:00",
        resurrect=False,
    )
    store.set_override(conn, stable_id="sid-has-override-001", override="vocal", note="I heard singing")
    before = store.get_verdict(conn, "sid-has-override-001")
    assert before is not None

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert report.skipped.get(library_verdicts.SKIP_HAS_OVERRIDE) == ("sid-has-override-001",)
    verdict = store.get_verdict(conn, "sid-has-override-001")
    assert verdict is not None
    assert verdict.verdict == before.verdict
    assert verdict.coverage_pct == before.coverage_pct
    assert verdict.computed_at == before.computed_at
    assert verdict.override == "vocal"
    assert verdict.effective == "vocal"


def test_backfill_never_clobbers_a_row_from_another_producer(conn, data_dir) -> None:
    """LYR-06 P1 BLOCKING fix (CLAUDE-review round 7, PR #2611,
    library_verdicts.py:216... store.py:336): a row with NULL
    ``words_content_hash`` and NULL ``override`` is NOT proof it is
    coverage-only. An ASR/karaoke "no-lyrics" verdict with no words fits
    that same test -- no words to hash, never overridden -- but it is a
    REAL judgement from a different producer. No ffmpeg / MP3-loader
    dependency: the source guard fires before the bundle is ever loaded,
    symmetric with ``test_backfill_never_clobbers_word_level_data`` and
    ``test_backfill_never_clobbers_an_overridden_row`` above."""
    seed_track(conn, "sid-other-source-001")
    _write_bundle_dir_stub(_stems_root(data_dir), "sid-other-source-001")
    store.upsert_verdict(
        conn,
        stable_id="sid-other-source-001",
        verdict="no-lyrics",
        coverage_pct=2.0,
        source="asr:no-lyrics-v2",
        language_iso3=None,
        n_words=None,
        n_lines=None,
        pct_witness_red=None,
        pipeline_version="asr-v2",
        words_content_hash=None,
        computed_at="2026-09-01T00:00:00.000000+00:00",
        resurrect=False,
    )
    before = store.get_verdict(conn, "sid-other-source-001")
    assert before is not None

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ()
    assert report.skipped.get(library_verdicts.SKIP_HAS_OTHER_SOURCE) == ("sid-other-source-001",)
    verdict = store.get_verdict(conn, "sid-other-source-001")
    assert verdict is not None
    assert verdict.verdict == before.verdict
    assert verdict.coverage_pct == before.coverage_pct
    assert verdict.source == before.source
    assert verdict.computed_at == before.computed_at


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_backfill_rerun_is_a_no_op(conn, data_dir) -> None:
    seed_track(conn, "sid-rerun-001")
    _write_bundle(_stems_root(data_dir), "sid-rerun-001", vocal_loud=True)
    first = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )
    assert first.processed == ("sid-rerun-001",)
    before = store.get_verdict(conn, "sid-rerun-001")
    assert before is not None

    second = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert second.processed == ()
    assert second.skipped.get(library_verdicts.SKIP_UP_TO_DATE) == ("sid-rerun-001",)
    after = store.get_verdict(conn, "sid-rerun-001")
    assert after is not None
    assert after.computed_at == before.computed_at, "nothing was recomputed"


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_a_replaced_bundle_forces_recompute(conn, data_dir) -> None:
    """The resumability key is the BUNDLE's source hash, not just presence."""
    seed_track(conn, "sid-replaced-001")
    _write_bundle(
        _stems_root(data_dir),
        "sid-replaced-001",
        vocal_loud=True,
        source_sha256="1" * 64,
    )
    library_verdicts.backfill_verdicts(conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False)
    first_verdict = store.get_verdict(conn, "sid-replaced-001")
    assert first_verdict is not None and first_verdict.verdict == "vocal"

    shutil.rmtree(_stems_root(data_dir) / "sid-replaced-001")
    _write_bundle(
        _stems_root(data_dir),
        "sid-replaced-001",
        vocal_loud=False,
        source_sha256="2" * 64,
    )
    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=False, limit=None, include_reserved=False
    )

    assert report.processed == ("sid-replaced-001",)
    second_verdict = store.get_verdict(conn, "sid-replaced-001")
    assert second_verdict is not None
    assert second_verdict.verdict == "no-lyrics"
