"""Contract tests for the relocate-files router (LANE reconcile-router).

Requirements (node ``relocate-files``):

* [if] a broken track's dead path has a matching file under the configured
  music roots [then] ``GET /relocate/candidates/{id}`` returns it ranked by
  the same triple-validation scoring as ``apps.reconcile.locate``.
* [if] no music roots are configured/present (cloud sandbox, CI) [then]
  candidates comes back empty -- never an error -- since this is a real
  filesystem scan, not mocked data.
* [if] a track is streaming or pathless [then] candidates comes back empty
  with ``original_path: null`` -- nothing local to relocate.
* [if] ``POST /relocate/{id}/apply`` is called without ``confirm: true``, or
  with a ``new_path`` that doesn't exist on disk [then] 422, no write.
* [if] the track has no rekordbox vendor mapping [then] apply patches the
  state-layer ``file_path`` via the same If-Match contract as
  ``PATCH /tracks/{id}``.
* [if] the track has a rekordbox vendor mapping but this environment has no
  live rekordbox database [then] apply 503s cleanly (local-verify-deferred)
  -- it must never silently no-op or crash.

Uses InMemoryBackend + real tmp files (disk truth, no mocked stat results);
rb_vendor.bulk_rb_meta is monkeypatched, same pattern as
tests/test_reconcile_route.py.
"""

from __future__ import annotations

from tests.test_relocate_route_support import (  # noqa: F401
    TRACK_SECONDS,
    _apply_body,
    _candidate_identity,
    _current_etag,
    _swap_candidate_after_mutation_guard_opens,
    _swap_candidate_after_scan,
    _vendor_meta,
    _write_wav,
    backend,
    client,
    library,
    pytestmark,
)

pytest_plugins = ["tests.test_relocate_route_support"]
