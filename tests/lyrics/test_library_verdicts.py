"""Library-scale stem-coverage lyric_verdict backfill (LYR-06).

- if the reserved-100 guard is dropped then a QA-held-back track gets a
  computed verdict instead of being refused -- broken
- if the has-words guard is dropped then a real ASR/aligner row's
  words_content_hash / n_words get NULLed by a coverage-only recompute --
  broken
- if a corrupt bundle is silently skipped instead of reported failed then an
  operator cannot tell "nothing to do" from "something is broken" -- broken
- if the resumability check stops comparing the bundle's own source hash
  then a re-run either loops forever recomputing unchanged bundles, or
  (worse) never notices a replaced bundle -- broken
- if a human override stops surviving this backfill then the human is not
  being obeyed -- broken

Fixtures are REAL audio: ffmpeg renders a 440Hz sine ("vocal" signal) and
true digital silence ("instrumental" signal) to MP3, written as demucs4
schema-v1 bundles -- the actual on-disk shape for 915 of the maintainer's 921
present-with-stems tracks (Mon 14 Sep 2026 measurement). This depends on PR
#2593 (v1 bundles load MP3/FLAC parts by their own container): every test
here is skipped, not failed, when that fix is not present in
apps.webui.server.stem_artifacts, so this suite is honest about its own
dependency rather than red for an unrelated reason. See
apps.lyrics/library_verdicts.py's module docstring for the merge-order note.

Split from a single module into sibling tests under 600 lines each:

- ``library_verdicts_test_support.py`` -- shared fixtures and bundle writers
- ``test_library_verdicts_backfill.py`` -- backfill orchestration guards
- ``test_library_verdicts_freshness.py`` -- bundle identity freshness
- ``test_library_verdicts_faults.py`` -- post-load filesystem faults
- ``test_library_verdicts_cache.py`` -- vocal-cache identity guards
- ``test_library_verdicts_controls.py`` -- races, dry-run, limits, reserved ids

Sibling modules hold the tests; this file is the public import surface (issue
#10943, parent #1390). Shared helpers live in ``library_verdicts_test_support.py``.
"""

from __future__ import annotations

from tests.lyrics.library_verdicts_test_support import (  # noqa: F401
    DURATION_S,
    _RUNNING_AS_ROOT,
    _mutate_manifest_model_version,
    _rewrite_part_same_duration,
    _seed_matching_cache,
    _stems_root,
    _write_bundle,
    _write_bundle_dir_stub,
    _write_corrupt_bundle,
    _write_wav_bundle,
    requires_ffmpeg,
    require_pinnable_stem_parts,
    requires_mp3_loader,
)
