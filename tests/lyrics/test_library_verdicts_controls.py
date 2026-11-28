"""Concurrency, dry-run, limit, and reserved-id cases (LYR-06).

Split from ``test_library_verdicts.py``: SQLite race losses, coverage-only updates,
dry-run, limit caps, and reserved-100 loader policy.
"""

from __future__ import annotations

import json

import pytest

from apps.lyrics import library_verdicts, store
from apps.shared.state import db as state_db
from apps.vocals import cache as vcache
from apps.vocals import from_stems as vfrom_stems
from apps.webui.server.stem_artifacts import load_stem_bundle

from .conftest import seed_track
from .library_verdicts_test_support import (
    _seed_matching_cache,
    _stems_root,
    _write_bundle,
    _write_wav_bundle,
    requires_ffmpeg,
    requires_mp3_loader,
)


# -----------------------------------------------------------------------------
# backfill vs. a concurrent word-data write: fast, stdlib-only (a WAV bundle
# plus a matching vocal-cache entry means no ffmpeg/soundfile decode either).
# -----------------------------------------------------------------------------
def test_backfill_never_clobbers_a_word_row_written_during_the_race(conn, data_dir) -> None:
    """P1 BLOCKING fix (Devin review, PR #2611, library_verdicts.py:304),
    strengthened by a Sol follow-up review at 8d2dc8ddb9, then REWRITTEN for
    a Sol round-6 review (PR #2611): the earlier version of this test drove
    the race by ``monkeypatch.setattr``-ing ``coverage_pct_for_bundle``,
    fabricating the scheduling point instead of exercising a genuine
    concurrent writer -- against this project's no-mocks test contract. This
    version drives the SAME race with REAL SQLite concurrency: the scan
    phase runs for real and captures its candidate, a SEPARATE
    ``sqlite3`` connection (:func:`apps.shared.state.db.open_rw` on the SAME
    on-disk db file -- a genuinely different connection, not a second handle
    faked in-process) commits a real word-level row, and ONLY THEN does the
    write step run with that now-stale candidate -- the exact shape
    ``backfill_verdicts``'s own scan-then-write loop uses, just driven one
    candidate at a time so the concurrent write can land for real in
    between.

    The first fix (``COALESCE``-preserving n_words/n_lines/words_content_hash
    inside the SHARED ``upsert_verdict``) protected only those three columns
    -- the Sol follow-up pointed out that verdict/coverage_pct/source/
    language_iso3/pct_witness_red/pipeline_version/computed_at were all still
    silently overwritten with stem-only values. This test asserts the row
    that landed mid-race survives WHOLLY intact, every column, and that the
    write step reports the loss as a race
    (:attr:`library_verdicts._WriteOutcome.race_lost`), never a silent
    success."""
    seed_track(conn, "sid-race-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-race-001", source_sha256="9" * 64)
    bundle = load_stem_bundle("sid-race-001", stems_dir=stems_root)
    _seed_matching_cache(data_dir, "sid-race-001", bundle, coverage_pct=5.0)

    # Scan phase: a real, unmocked candidate capture -- the row has no
    # verdict at all yet, so the scan schedules a fresh compute.
    demucs_root, roformer_root = library_verdicts._bundle_roots(data_dir)
    scan_outcome = library_verdicts._scan_candidate(
        conn,
        "sid-race-001",
        reserved=frozenset(),
        demucs_root=demucs_root,
        roformer_root=roformer_root,
    )
    assert scan_outcome.attempt is not None, "setup bug: scan must find a fresh candidate"

    # REAL concurrent writer: a genuinely separate connection to the SAME
    # on-disk db file, committing a real word-level row for this stable_id
    # -- not a function call intercepted in-process. Every field a
    # coverage-only write could otherwise touch gets a distinctive,
    # non-default value so the assertions below can catch ANY of them
    # getting overwritten.
    second_conn = state_db.open_rw(data_dir / "state" / "state.db", apply_schema=False)
    try:
        store.upsert_verdict(
            second_conn,
            stable_id="sid-race-001",
            verdict="vocal",
            coverage_pct=91.0,
            source="asr-real-run",
            language_iso3="eng",
            n_words=42,
            n_lines=6,
            pct_witness_red=12.5,
            pipeline_version="asr-v9",
            words_content_hash="a" * 64,
            computed_at="2026-09-14T00:00:00Z",
            resurrect=False,
        )
    finally:
        second_conn.close()

    # Write step, driven with the STALE candidate captured BEFORE the
    # concurrent write landed -- the same call backfill_verdicts's own
    # write loop makes for each scanned candidate.
    write_outcome = library_verdicts._write_candidate(conn, data_dir, *scan_outcome.attempt)

    assert write_outcome.race_lost is True, "a race loss must be detected, not silently written over"
    assert write_outcome.fail_reason is None
    verdict = store.get_verdict(conn, "sid-race-001")
    assert verdict is not None
    # EVERY field of the word-level row must survive untouched -- not just
    # the three word columns a narrower, earlier fix protected.
    assert verdict.verdict == "vocal"
    assert verdict.coverage_pct == 91.0
    assert verdict.source == "asr-real-run"
    assert verdict.language_iso3 == "eng"
    assert verdict.n_words == 42
    assert verdict.n_lines == 6
    assert verdict.pct_witness_red == 12.5
    assert verdict.pipeline_version == "asr-v9"
    assert verdict.words_content_hash == "a" * 64
    assert verdict.computed_at == "2026-09-14T00:00:00Z"


def test_backfill_never_clobbers_a_row_overridden_during_the_race(conn, data_dir) -> None:
    """Sibling of the word-level race test above, same defect class (Sol
    review round 4, PR #2611, library_verdicts.py:308), REWRITTEN the same
    way for the Sol round-6 review: a genuinely separate
    :func:`apps.shared.state.db.open_rw` connection on the SAME db file
    commits a real ``set_override`` call between a real scan capture and the
    write step, instead of a monkeypatched ``coverage_pct_for_bundle``."""
    seed_track(conn, "sid-override-race-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-override-race-001", source_sha256="8" * 64)
    bundle = load_stem_bundle("sid-override-race-001", stems_dir=stems_root)
    # A matching vocal-cache entry means the write side's coverage lookup is
    # served from cache, not a real audio decode -- fast, stdlib-only, same
    # pattern as the word-level race test above.
    _seed_matching_cache(data_dir, "sid-override-race-001", bundle, coverage_pct=4.0)

    # A genuine PRE-EXISTING coverage-only row, stamped stale enough (an old
    # pipeline_version/source pair) that the scan schedules a real recompute
    # rather than skipping it as already up to date. set_override requires
    # an existing computed row, so this is also the setup for that.
    store.upsert_stem_coverage_verdict(
        conn,
        stable_id="sid-override-race-001",
        verdict="no-lyrics",
        coverage_pct=3.0,
        source="stem-coverage:v1:" + "0" * 64,
        pipeline_version="stale-pre-race-version",
        computed_at="2026-09-01T00:00:00.000000+00:00",
    )
    before = store.get_verdict(conn, "sid-override-race-001")
    assert before is not None and before.override is None

    demucs_root, roformer_root = library_verdicts._bundle_roots(data_dir)
    scan_outcome = library_verdicts._scan_candidate(
        conn,
        "sid-override-race-001",
        reserved=frozenset(),
        demucs_root=demucs_root,
        roformer_root=roformer_root,
    )
    assert scan_outcome.attempt is not None, "setup bug: scan must find a stale-but-live candidate"

    # REAL concurrent human override, via a genuinely separate connection to
    # the SAME on-disk db file, landing between the scan capture above and
    # the write step below.
    second_conn = state_db.open_rw(data_dir / "state" / "state.db", apply_schema=False)
    try:
        store.set_override(
            second_conn,
            stable_id="sid-override-race-001",
            override="vocal",
            note="race override",
        )
    finally:
        second_conn.close()

    write_outcome = library_verdicts._write_candidate(conn, data_dir, *scan_outcome.attempt)

    assert write_outcome.race_lost is True, "a race loss must be detected, not silently written over"
    assert write_outcome.fail_reason is None
    verdict = store.get_verdict(conn, "sid-override-race-001")
    assert verdict is not None
    # The computed fields from BEFORE the race must survive untouched --
    # this write must never overwrite them just because the override itself
    # would separately survive via the ON CONFLICT column omission.
    assert verdict.verdict == before.verdict
    assert verdict.coverage_pct == before.coverage_pct
    assert verdict.source == before.source
    assert verdict.pipeline_version == before.pipeline_version
    assert verdict.computed_at == before.computed_at
    assert verdict.override == "vocal"
    assert verdict.override_note == "race override"
    assert verdict.effective == "vocal"


def test_backfill_updates_a_coverage_only_row(conn, data_dir) -> None:
    """Opposite-direction control for the test above: a row that has NOT
    gone word-level (coverage-only, or absent entirely) IS updated by the
    backfill. ``upsert_stem_coverage_verdict``'s atomic guard only ever
    blocks a row that already carries ``words_content_hash`` -- it must
    never become a guard against writing at all."""
    seed_track(conn, "sid-coverage-update-001")
    stems_root = _stems_root(data_dir)
    _write_wav_bundle(stems_root, "sid-coverage-update-001", source_sha256="7" * 64)
    bundle = load_stem_bundle("sid-coverage-update-001", stems_dir=stems_root)
    cache_path = vcache.cache_path(data_dir, "sid-coverage-update-001")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "schema": vcache.VOCAL_CACHE_SCHEMA,
                "coverage_pct": 3.0,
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

    assert report.processed == ("sid-coverage-update-001",)
    assert library_verdicts.SKIP_PROTECTED_ROW_RACE not in report.skipped
    verdict = store.get_verdict(conn, "sid-coverage-update-001")
    assert verdict is not None
    assert verdict.coverage_pct == 3.0
    assert verdict.verdict == "no-lyrics"
    assert verdict.words_content_hash is None


@requires_ffmpeg
@requires_mp3_loader
def test_dry_run_writes_nothing(conn, data_dir) -> None:
    seed_track(conn, "sid-dryrun-001")
    _write_bundle(_stems_root(data_dir), "sid-dryrun-001", vocal_loud=True)

    report = library_verdicts.backfill_verdicts(
        conn, data_dir=data_dir, dry_run=True, limit=None, include_reserved=False
    )

    assert report.processed == ("sid-dryrun-001",)
    assert store.get_verdict(conn, "sid-dryrun-001") is None


@requires_ffmpeg
@requires_mp3_loader
@pytest.mark.requires_audio_stack
def test_limit_caps_the_computed_set_not_the_skips(conn, data_dir) -> None:
    seed_track(conn, "sid-limit-a")
    seed_track(conn, "sid-limit-b")
    seed_track(conn, "sid-limit-reserved")
    _write_bundle(_stems_root(data_dir), "sid-limit-a", vocal_loud=True)
    _write_bundle(_stems_root(data_dir), "sid-limit-b", vocal_loud=True)
    _write_bundle(_stems_root(data_dir), "sid-limit-reserved", vocal_loud=True)
    (data_dir / "state").mkdir(parents=True, exist_ok=True)
    (data_dir / "state" / library_verdicts.RESERVED_FILENAME).write_text(
        json.dumps({"tracks": [{"stable_id": "sid-limit-reserved"}]}), encoding="utf-8"
    )

    report = library_verdicts.backfill_verdicts(conn, data_dir=data_dir, dry_run=False, limit=1, include_reserved=False)

    assert len(report.processed) == 1
    assert report.skipped.get(library_verdicts.SKIP_RESERVED) == ("sid-limit-reserved",)
    assert report.candidates == 3


def test_reserved_ids_absent_file_reserves_nothing(tmp_path: Path) -> None:
    """A fresh install has no reserved-100 file (it is a QA artifact written
    by hand) and ``include_reserved`` defaults to False, so absence must read
    as "nothing reserved", the same policy ADR-0024's hydration loader has
    for the same file. Round 7 briefly raised here, which would have refused
    every default backfill on every machine but the QA one. Built straight
    from ``tmp_path``, not the file-level ``data_dir`` fixture (which stubs a
    reserved file), so the file is genuinely absent."""
    assert library_verdicts.load_reserved_ids(tmp_path / "data") == frozenset()


def test_reserved_ids_policy_matches_the_hydration_loader(tmp_path: Path) -> None:
    """One file, two readers: they must agree on absent AND on present."""
    from apps.cloud import stem_hydration

    data_dir = tmp_path / "data"
    assert library_verdicts.load_reserved_ids(data_dir) == stem_hydration.load_reserved_ids(data_dir)
    (data_dir / "state").mkdir(parents=True)
    (data_dir / "state" / library_verdicts.RESERVED_FILENAME).write_text(
        '{"tracks": [{"stable_id": "a"}, {"stable_id": "b"}]}', encoding="utf-8"
    )
    assert library_verdicts.load_reserved_ids(data_dir) == frozenset({"a", "b"})
    assert stem_hydration.load_reserved_ids(data_dir) == frozenset({"a", "b"})


def test_reserved_ids_raises_when_path_is_a_directory(tmp_path: Path) -> None:
    """``Path.is_file()`` (the pre-fix check) reads False for a directory
    sitting where the reserved file is expected too, silently folding that
    anomaly into the same "unset" path this fix closes -- the identical
    pattern this module already rejects for the vocal-cache read in
    ``_cached_coverage_pct``."""
    a_data_dir = tmp_path / "data"
    (a_data_dir / "state" / library_verdicts.RESERVED_FILENAME).mkdir(parents=True)
    with pytest.raises(library_verdicts.ReservedIdsError):
        library_verdicts.load_reserved_ids(a_data_dir)


def test_reserved_ids_raises_on_malformed_json(tmp_path: Path) -> None:
    a_data_dir = tmp_path / "data"
    reserved = a_data_dir / "state" / library_verdicts.RESERVED_FILENAME
    reserved.parent.mkdir(parents=True)
    reserved.write_text("not valid json", encoding="utf-8")
    with pytest.raises(library_verdicts.ReservedIdsError):
        library_verdicts.load_reserved_ids(a_data_dir)


def test_reserved_ids_loads_ids_from_a_present_file(tmp_path: Path) -> None:
    """Opposite-direction control for the three tests above: a genuinely
    PRESENT, well-formed reserved file still loads its ids -- the fail-
    closed fix must not overshoot into refusing every reserved file, only a
    missing/unreadable/malformed one."""
    a_data_dir = tmp_path / "data"
    reserved = a_data_dir / "state" / library_verdicts.RESERVED_FILENAME
    reserved.parent.mkdir(parents=True)
    reserved.write_text(
        json.dumps({"tracks": [{"stable_id": "sid-a"}, {"stable_id": "sid-b"}]}),
        encoding="utf-8",
    )
    assert library_verdicts.load_reserved_ids(a_data_dir) == frozenset({"sid-a", "sid-b"})


def test_negative_limit_is_rejected(conn, data_dir) -> None:
    with pytest.raises(ValueError, match="limit"):
        library_verdicts.backfill_verdicts(conn, data_dir=data_dir, dry_run=False, limit=-1, include_reserved=False)
