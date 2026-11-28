"""Pure-function tests for :mod:`apps.sync.usb.pioneer.differ`.

The full round-trip matrix in ``test_diff_matrix.py`` only runs when
sqlcipher3 is installed and at least one fixture resolves. These tests
exercise the *pure* logic paths that can run cheaply anywhere:

* ``diff_snapshots`` — every verdict branch under both modes,
  including snapshot-error propagation, missing-table / removal
  detection, and both success verdicts.
* ``OneLibrarySchemaSnapshot`` / ``OneLibraryTableStats`` dataclass
  ergonomics (``table_rows`` + ``distinct_ids`` default).
* ``MatrixRow.to_dict`` round-trip.
* ``render_matrix_markdown`` / ``render_matrix_json`` formatting.
* ``_fmt_set_delta`` — truncation at the ``limit`` threshold.
* ``_head_hex`` / ``_sha256`` / ``_relative_files`` file helpers.
* ``build_report`` fallback when ``exportLibrary.db`` is absent
  (exercises the legacy markdown path without opening a database).
* ``diff_pair_cli`` (stdout + file output flow).
* ``discover_fixtures`` + ``run_matrix`` error rows for unavailable
  and malformed fixtures (no database reader required for either path).
* ``round_trip_via_writer`` missing-template error.
* ``snapshot_onelibrary`` handles an absent reader module gracefully.

Requirement: CAT-06.
"""

from .test_differ_pure_support import _env_var, _snap

__all__ = ["_env_var", "_snap"]
