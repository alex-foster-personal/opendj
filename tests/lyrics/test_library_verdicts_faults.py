"""Post-load filesystem fault cases for library verdict backfill (LYR-06).

Split from ``test_library_verdicts.py``: vanished parts, permission faults, bundle
replacement between scan and write, decode races, and sibling continuation.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from apps.lyrics import library_verdicts, store
from apps.webui.server.stem_artifacts import load_stem_bundle
from tests.stems import fifo_part
from tests.stems.swap_in import swap_in

from .conftest import seed_track
from .library_verdicts_test_support import (
    _RUNNING_AS_ROOT,
    _mutate_manifest_model_version,
    _seed_matching_cache,
    _stems_root,
    _write_publishable_bundle,
    _write_wav_bundle,
    require_pinnable_stem_parts,
)


# -----------------------------------------------------------------------------
# post-load filesystem faults (Sol review round 6, PR #2611): after
# load_stem_bundle succeeds, _bundle_source_label / _cached_coverage_pct
# re-stat the manifest and every part file a SECOND time (see
# bundle_stem_identity's docstring). A part removed or made unreadable in
# that interval must be reported as a per-track FAILURE, never abort the
# whole backfill and never be silently skipped. Every fault below is REAL:
# a genuine successful load followed by a real os.remove()/chmod(0o000) on
# the same bundle -- no monkeypatching load_stem_bundle, _bundle_source_
# label, or bundle_stem_identity anywhere in this section. Single-threaded
# Python has no way to pause a synchronous _scan_candidate/backfill_verdicts
# call BETWEEN its internal load and its internal re-stat to inject the
# mutation mid-flight without a timing race (rejected: flaky, and this
# project's no-mocks rule bars faking the scheduling point instead) -- so
# these tests call the exact post-load seams _scan_candidate/backfill_
# verdicts are built from (_classify_loaded_bundle, _write_candidate)
# directly, with the real mutation performed in between, proving the SAME
# production code the orchestration calls internally.
# -----------------------------------------------------------------------------
def test_classify_loaded_bundle_reports_a_vanished_part_as_a_failure(data_dir) -> None:
    """P1 BLOCKING fix (Sol review round 6, PR #2611, library_verdicts.py
    _scan_candidate / _bundle_source_label): a part removed after a real,
    successful load must come back as _ScanOutcome.fail_reason, never raise
    and propagate out of the scan phase (which would abort the whole run for
    every OTHER candidate too)."""
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-vanish-scan-001", source_sha256="1" * 64)
    # a REAL, successful load
    bundle = load_stem_bundle("sid-vanish-scan-001", stems_dir=stems_root)
    (bundle_dir / "vocals.wav").unlink()  # a REAL part gone, in the post-load window

    outcome = library_verdicts._classify_loaded_bundle("sid-vanish-scan-001", None, bundle)

    assert outcome.attempt is None
    assert outcome.skip_reason is None
    assert outcome.fail_reason is not None
    assert "vocals.wav" in outcome.fail_reason


@pytest.mark.skipif(
    _RUNNING_AS_ROOT,
    reason="root bypasses filesystem permission checks; mode 000 cannot produce a real permission failure under root",
)
def test_classify_loaded_bundle_reports_an_unreadable_bundle_dir_as_a_failure(
    data_dir,
) -> None:
    """Sibling real fixture: the bundle DIRECTORY made unreadable (mode 000)
    after a successful load blocks the second stat() pass with a genuine,
    kernel-enforced ``PermissionError`` -- a different real-fault flavor
    from a removed part, same code path."""
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-unreadable-scan-001", source_sha256="2" * 64)
    bundle = load_stem_bundle("sid-unreadable-scan-001", stems_dir=stems_root)
    bundle_dir.chmod(0o000)
    try:
        outcome = library_verdicts._classify_loaded_bundle("sid-unreadable-scan-001", None, bundle)
    finally:
        # Restore so pytest's tmp_path teardown can remove it.
        bundle_dir.chmod(0o755)

    assert outcome.fail_reason is not None
    assert outcome.attempt is None
    assert outcome.skip_reason is None


def test_cached_coverage_pct_raises_when_a_part_vanishes_after_load(data_dir) -> None:
    """Same real fault, the SECOND unguarded call site (Sol review round 6):
    ``_cached_coverage_pct``'s bundle-identity comparison re-checks
    ``bundle_stem_identity`` in the WRITE phase, independently of the scan
    phase's own check. A part removed after load must raise ``RuntimeError``
    here (matching this function's existing pattern for its OTHER
    filesystem read, the vocal-cache file itself) so ``backfill_verdicts``'s
    write loop -- which already catches ``RuntimeError`` -- turns it into a
    per-track FAILURE instead of an unhandled ``OSError`` aborting the run."""
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-vanish-cache-001", source_sha256="3" * 64)
    bundle = load_stem_bundle("sid-vanish-cache-001", stems_dir=stems_root)
    _seed_matching_cache(data_dir, "sid-vanish-cache-001", bundle, coverage_pct=42.0)
    (bundle_dir / "drums.wav").unlink()  # a REAL part gone, after both the load AND the cache seed

    with pytest.raises(RuntimeError, match="could not be re-checked"):
        library_verdicts._cached_coverage_pct(data_dir, "sid-vanish-cache-001", bundle)


def test_write_candidate_reports_a_vanished_part_as_a_failure_not_an_abort(conn, data_dir) -> None:
    """End-to-end proof for the write-phase seam ``backfill_verdicts`` calls
    internally: given a candidate whose bundle was scanned and cached
    successfully, then a real part vanishes before the write step runs,
    ``_write_candidate`` must return ``_WriteOutcome.fail_reason`` -- never
    raise -- so the caller's loop can keep going to the next candidate."""
    seed_track(conn, "sid-vanish-write-001")
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, "sid-vanish-write-001", source_sha256="4" * 64)
    bundle = load_stem_bundle("sid-vanish-write-001", stems_dir=stems_root)
    expected_source = library_verdicts._bundle_source_label(bundle)  # the SCAN phase's own call
    _seed_matching_cache(data_dir, "sid-vanish-write-001", bundle, coverage_pct=17.0)
    (bundle_dir / "bass.wav").unlink()  # real fault, landing AFTER the scan already succeeded

    outcome = library_verdicts._write_candidate(conn, data_dir, "sid-vanish-write-001", bundle, expected_source)

    assert outcome.fail_reason is not None
    assert outcome.race_lost is False
    assert store.get_verdict(conn, "sid-vanish-write-001") is None


@pytest.mark.requirement("STEM-58")
def test_write_candidate_refuses_a_bundle_replaced_after_the_scan(conn, data_dir) -> None:
    """[if] a publisher replaces the bundle between the scan and the write [then] nothing is written under the scanned label, [else stop].

    The scan captures ``bundle`` and ``expected_source`` without the lock; a
    re-separation that lands before the write would have its stems measured
    and stored under the old generation's identity (Codex on #6820). The new
    generation here carries a matching vocal-cache entry, so without the
    check its coverage is written straight away. Control: a fresh scan of the
    new generation writes it, under its own label.

    MUTATION TARGET: drop the ``_source_label(bundle, identity) !=
    expected_source`` check in ``coverage_pct_for_bundle``.
    """
    sid = "sid-replaced-after-scan-001"
    seed_track(conn, sid)
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, sid, source_sha256="7" * 64)
    scanned = load_stem_bundle(sid, stems_dir=stems_root)
    scanned_source = library_verdicts._bundle_source_label(scanned)

    _mutate_manifest_model_version(bundle_dir, "9.9.9")  # a re-separation lands
    replaced = load_stem_bundle(sid, stems_dir=stems_root)
    _seed_matching_cache(data_dir, sid, replaced, coverage_pct=88.0)

    outcome = library_verdicts._write_candidate(conn, data_dir, sid, scanned, scanned_source)
    assert outcome.fail_reason is not None and "changed since the scan" in outcome.fail_reason
    assert store.get_verdict(conn, sid) is None

    replaced_source = library_verdicts._bundle_source_label(replaced)
    assert replaced_source != scanned_source
    rescanned = library_verdicts._write_candidate(conn, data_dir, sid, replaced, replaced_source)
    assert rescanned.fail_reason is None and rescanned.reused_cache is True
    verdict = store.get_verdict(conn, sid)
    assert verdict is not None and verdict.source == replaced_source, (
        "control: the new generation is written under its own label"
    )


@pytest.mark.requirement("STEM-58")
@pytest.mark.parametrize("path", ["cached", pytest.param("derived", marks=pytest.mark.requires_audio_stack)])
def test_the_verdict_is_written_before_a_waiting_swap_can_land(conn, data_dir, tmp_path, monkeypatch, path) -> None:
    """[if] a swap can land between the last generation check and the verdict upsert [then] fail, [else stop].

    Control: the swap lands right after the upsert returns.

    A swap that landed there stored the old generation's verdict while the
    new stems were live, and the library rows read ``lyric_verdict`` without
    comparing its source to the bundle (Codex on #6820). Here a real writer
    starts a swap the moment the upsert is reached and is given time to land
    before the row is written; the row must still describe the bundle on
    disk at that instant, and the swap must land once the upsert returns.

    MUTATION TARGET: write the verdict after ``publish_coverage_for_bundle``
    returns (outside the bundle lock) and the swap lands first, on both the
    cached and the derived path.
    """
    import threading
    import time

    sid = f"sid-swap-at-upsert-{path}"
    seed_track(conn, sid)
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, sid)
    fresh = _write_publishable_bundle(tmp_path / "fresh", sid, model_version="9.9.9")
    bundle = load_stem_bundle(sid, stems_dir=stems_root)
    source = library_verdicts._bundle_source_label(bundle)
    if path == "cached":
        _seed_matching_cache(data_dir, sid, bundle, coverage_pct=12.0)

    def swap() -> None:
        swap_in(fresh, bundle_dir)

    writer = threading.Thread(target=swap)
    live_at_upsert: list[str] = []
    real_upsert = store.upsert_stem_coverage_verdict

    def upsert_as_a_swap_waits(*args, **kwargs):
        writer.start()
        time.sleep(0.5)  # the swap's chance to land, if nothing holds it off
        live_at_upsert.append(library_verdicts._bundle_source_label(load_stem_bundle(sid, stems_dir=stems_root)))
        return real_upsert(*args, **kwargs)

    monkeypatch.setattr(store, "upsert_stem_coverage_verdict", upsert_as_a_swap_waits)
    outcome = library_verdicts._write_candidate(conn, data_dir, sid, bundle, source)
    writer.join(timeout=30)

    assert outcome.fail_reason is None and outcome.reused_cache is (path == "cached")
    assert live_at_upsert == [source], "the swap landed between the generation check and the verdict"
    verdict = store.get_verdict(conn, sid)
    assert verdict is not None and verdict.source == source
    # Control: the swap was only held off, not lost.
    assert not writer.is_alive()
    assert library_verdicts._bundle_source_label(load_stem_bundle(sid, stems_dir=stems_root)) != source


@pytest.mark.requirement("STEM-58")
@pytest.mark.requires_audio_stack
@pytest.mark.skipif(not fifo_part.HAS_FIFO, reason=fifo_part.SKIP_REASON)
@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17094",
)
def test_coverage_decodes_outside_the_lock_and_refuses_a_bundle_replaced_mid_decode(data_dir, tmp_path) -> None:
    """[if] a writer replaces the bundle while its parts decode [then] no coverage is returned for it, [else stop].

    The decode no longer holds the bundle lock, so an id sharing its stripe
    is not held up for a whole decode (Codex on #6821); the identity is
    re-read under the lock afterward instead (Codex on #6820). The scanned
    bundle's ``other`` part is a FIFO, so the real decoder waits inside the
    bundle until fed, and a real writer swaps a new generation in at that
    moment if the lock is free (tests/stems/fifo_part.py). Control: the same
    bundle with no writer is measured.

    MUTATION TARGETS: hold ``held_for_read`` around the decode (the writer
    never runs); drop the re-check in ``derive_from_generation`` (the
    replaced bundle's coverage is returned).
    """
    from apps.stems.bundle_lock import bundle_lock_path

    sid = "sid-replaced-mid-decode-001"
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, sid)
    fresh = _write_publishable_bundle(tmp_path / "fresh", sid)
    bundle = load_stem_bundle(sid, stems_dir=stems_root)
    held = fifo_part.make_fifo(bundle_dir / "other.wav")
    # After make_fifo: a volume that cannot hard-link the FIFO decodes under the lock.
    require_pinnable_stem_parts(bundle)
    source = library_verdicts._bundle_source_label(bundle)
    lock_path = bundle_lock_path(data_dir, sid)

    with fifo_part.serving(bundle_dir / "other.wav", held, lock_path, []) as served:
        coverage, reused = library_verdicts.coverage_pct_for_bundle(data_dir, sid, bundle, expected_source=source)
    assert not served.errors and served.opens_under_lock == 0
    assert reused is False and coverage == 0.0, "control: a bundle nobody replaces is measured"

    swapped = threading.Event()

    def replace() -> None:
        swap_in(fresh, bundle_dir)
        swapped.set()

    # The order is forced, not raced (#17094): the reader takes the bundle lock twice
    # before it decodes (the identity re-check, then the pin step), and the writer
    # swaps right after the second release, while the decode waits on the FIFO,
    # which is only fed once the swap has landed.
    with (
        fifo_part.after_the_lock_is_released(
            lock_path, replace, nth_release=2, by_thread=threading.current_thread()
        ) as wrote,
        fifo_part.serving(bundle_dir / "other.wav", held, lock_path, [], feed_after=swapped) as served,
        pytest.raises(RuntimeError, match="changed while it was measured"),
    ):
        library_verdicts.coverage_pct_for_bundle(data_dir, sid, bundle, expected_source=source)
    assert not served.errors and not wrote.errors, (served.errors, wrote.errors)
    assert wrote.writers_run == 1, "decode ran outside the bundle lock, so the writer ran during decode"


def _wait_past_ctime_of(directory: Path, probe: Path) -> None:
    """Return once the clock stamps a fresh change later than ``directory``'s ctime.

    A kernel without fine-grained timestamps (the WSL runners) stamps ctime
    from a clock that ticks every few milliseconds, so renames landing in the
    tick that last changed the directory leave its ctime as it was, and the
    round trip below would be invisible for that reason alone.
    """
    floor = directory.stat().st_ctime_ns
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        probe.write_bytes(b"tick")
        if probe.stat().st_ctime_ns > floor:
            return
    raise AssertionError(f"the clock never stamped a ctime past {directory}'s in 5 s")


@pytest.mark.skipif(not fifo_part.HAS_FIFO, reason=fifo_part.SKIP_REASON)
def test_coverage_refuses_a_bundle_swapped_out_and_back_mid_decode(data_dir, tmp_path) -> None:
    """[if] a writer swaps another generation in and the original back while the parts decode [then] no coverage is returned, [else stop].

    Sol on #6820: after A -> B -> A every size, mtime and the manifest are
    A's again, so the identity alone matches, though a part read while B
    was in place came from B. The original directory's ctime moved with
    its renames, which ``_generation_marks`` compares.

    MUTATION TARGET: compare only ``bundle_stem_identity`` after the decode
    (the pre-fix check) and the round trip's coverage is returned.
    """
    from apps.stems.bundle_lock import bundle_lock, bundle_lock_path

    sid = "sid-swapped-and-back-001"
    stems_root = _stems_root(data_dir)
    bundle_dir = _write_wav_bundle(stems_root, sid)
    other = _write_wav_bundle(tmp_path / "other", sid)
    bundle = load_stem_bundle(sid, stems_dir=stems_root)
    require_pinnable_stem_parts(bundle)
    held = fifo_part.make_fifo(bundle_dir / "other.wav")
    source = library_verdicts._bundle_source_label(bundle)
    aside = tmp_path / "aside"

    def there_and_back() -> None:
        with bundle_lock(bundle_dir):
            _wait_past_ctime_of(bundle_dir, tmp_path / "clock-probe")
            bundle_dir.rename(aside)
            other.rename(bundle_dir)
            bundle_dir.rename(other)
            aside.rename(bundle_dir)

    with (
        fifo_part.serving(bundle_dir / "other.wav", held, bundle_lock_path(data_dir, sid), [there_and_back]) as served,
        pytest.raises(RuntimeError, match="changed while it was measured"),
    ):
        library_verdicts.coverage_pct_for_bundle(data_dir, sid, bundle, expected_source=source)
    assert not served.errors, served.errors
    assert served.writers_run == 1
    assert library_verdicts._bundle_source_label(bundle) == source, "control: the identity is A's again"


def test_backfill_continues_past_one_candidates_real_filesystem_fault(conn, data_dir) -> None:
    """Full-orchestration proof that a real post-load filesystem fault on
    ONE candidate is reported as a FAILURE by name while a SIBLING candidate
    is computed normally in the SAME run -- driven through
    ``backfill_verdicts``'s own two composable phases (``_scan_candidate``
    then ``_write_candidate``), in the same shape ``backfill_verdicts``
    itself uses them, because a single synchronous call to
    ``backfill_verdicts`` cannot be paused mid-flight to inject the real
    mutation exactly between its internal scan and write phases without a
    timing race. Every decision below (skip/fail/attempt, written/race/fail)
    is made by the SAME production functions ``backfill_verdicts`` calls;
    nothing here reimplements its logic."""
    seed_track(conn, "sid-vanish-sibling-victim-001")
    seed_track(conn, "sid-vanish-sibling-ok-001")
    stems_root = _stems_root(data_dir)
    demucs_root, roformer_root = library_verdicts._bundle_roots(data_dir)

    victim_dir = _write_wav_bundle(stems_root, "sid-vanish-sibling-victim-001", source_sha256="5" * 64)
    _write_wav_bundle(stems_root, "sid-vanish-sibling-ok-001", source_sha256="6" * 64)

    # Scan phase: both candidates load and classify successfully for real,
    # exactly as backfill_verdicts's own scan loop would do.
    victim_outcome = library_verdicts._scan_candidate(
        conn,
        "sid-vanish-sibling-victim-001",
        reserved=frozenset(),
        demucs_root=demucs_root,
        roformer_root=roformer_root,
    )
    ok_outcome = library_verdicts._scan_candidate(
        conn,
        "sid-vanish-sibling-ok-001",
        reserved=frozenset(),
        demucs_root=demucs_root,
        roformer_root=roformer_root,
    )
    assert victim_outcome.attempt is not None
    assert ok_outcome.attempt is not None
    # Both candidates get a matching vocal-cache entry BEFORE the mutation,
    # exactly as a real prior ``from-stems`` run would have left one -- this
    # is what routes the write phase through the vulnerable bundle-identity
    # comparison instead of a real (soundfile-dependent) decode.
    _seed_matching_cache(data_dir, "sid-vanish-sibling-victim-001", victim_outcome.attempt[1], coverage_pct=71.0)
    _seed_matching_cache(data_dir, "sid-vanish-sibling-ok-001", ok_outcome.attempt[1], coverage_pct=63.0)

    # The real fault: the victim's part vanishes AFTER its scan already
    # succeeded, before the write phase reaches it.
    (victim_dir / "other.wav").unlink()

    # Write phase: same call backfill_verdicts's own write loop makes, for
    # each scanned candidate in turn.
    victim_write = library_verdicts._write_candidate(conn, data_dir, *victim_outcome.attempt)
    ok_write = library_verdicts._write_candidate(conn, data_dir, *ok_outcome.attempt)

    assert victim_write.fail_reason is not None, "the victim must be a FAILURE, not silent"
    assert ok_write.fail_reason is None and ok_write.race_lost is False, (
        "the untouched sibling must still be computed normally in the same run"
    )
    assert store.get_verdict(conn, "sid-vanish-sibling-victim-001") is None
    ok_verdict = store.get_verdict(conn, "sid-vanish-sibling-ok-001")
    assert ok_verdict is not None
    assert ok_verdict.coverage_pct == 63.0
