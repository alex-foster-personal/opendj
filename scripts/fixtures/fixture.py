"""perf-lab fixture bundles: carry a few fully analyzed tracks to another machine.

Profiling on an empty or unanalyzed library skips the code that matters (beat
grids, phrases, key segments, waveform bands, cues drive most per-frame work),
so a cloud or test machine needs a handful of tracks exactly as a real library
holds them. This script moves them as one zip, stdlib only, any OS.

export (on the machine with the real library):
  python scripts/fixtures/fixture.py export --data-dir <repo>/data \
      --pick 6 --out ~/Desktop/odj-fixture.zip          # or --ids sid1,sid2
  Picks tracks whose audio exists and whose rekordbox ANLZ files (AnalysisDataPath
  in master.plain.db) are on disk, preferring 3-8 minute files, stopping at
  --max-audio-mb. Export maps those paths with the app's own resolver, so it
  runs from a checkout of this repo.

import (on the profiling machine):
  python scripts/fixtures/fixture.py import --zip odj-fixture.zip --data-dir /path/to/new/data
  Unpacks into a fresh data dir, then rewrites every stored path of the bundled
  tracks to the unpacked audio. The ANLZ files land in <data>/pioneer-share at
  their share-relative AnalysisDataPath with their original mtimes, so the
  backend serves them in remote library mode:
  MDT_LIBRARY_MODE=remote MDT_CRATE_ROOT=<data> python -m apps.engine_core serve --data-dir <data>
  Remote mode plays a Mac /Users/... path only through the path map; pack.py
  ensure maps <data> onto itself in <data>/path-map.json once the import is done.

The bundle holds: a consistent copy of state.db (VACUUM INTO) and of
master.plain.db when present, the bundled tracks' audio, every file under
state/ whose path names a bundled stable_id (anlz-cache, waveform caches,
stems with --with-stems), and manifest.json mapping each stable_id to its
original path. The state.db copy is the whole library's metadata (rows for
tracks without audio simply show as missing): treat the zip as private.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_FIXTURE_DIR = Path(__file__).resolve().parent
if str(_FIXTURE_DIR) not in sys.path:
    sys.path.insert(0, str(_FIXTURE_DIR))
_REPO_ROOT = _FIXTURE_DIR.parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# pack_bundle scans fixture.py for the MANIFEST_VERSION assignment on the next line.
MANIFEST_VERSION = 1

try:
    from fixture_bundle import (  # noqa: F401
        _bundle_problem,
        _bundled_library_problem,
        _fold,
        _member_name_problem,
        _member_path_problem,
        _untraced_anlz,
        _windows_component_problem,
    )
    from fixture_common import (  # noqa: F401
        LIBRARY_ROOTS,
        REPLACED_PREFIX,
        SHARE_ARC,
        _MAX_MEMBER_BYTES,
        _MAX_MTIME,
        _MAX_PATH_BYTES,
        _ROOT_DIRS,
        _ROOT_FILES,
        _WINDOWS_RESERVED,
        _columns,
        _ro_uri,
        _vacuum_copy,
    )
    from fixture_db_rewrite import (  # noqa: F401
        _rekordbox_ids,
        _rewrite_master_paths,
        _rewrite_state_paths,
    )
    from fixture_export import cmd_export
    from fixture_import import (  # noqa: F401
        _data_dir_problem,
        _install,
        _put_back_replaced,
        _remove,
        cmd_check,
        cmd_import,
    )
    from fixture_paths import (  # noqa: F401
        _anlz_sources,
        _duration_s,
        _state_files_for,
        _track_paths,
    )
except ImportError:
    from scripts.fixtures.fixture_bundle import (  # noqa: F401
        _bundle_problem,
        _bundled_library_problem,
        _fold,
        _member_name_problem,
        _member_path_problem,
        _untraced_anlz,
        _windows_component_problem,
    )
    from scripts.fixtures.fixture_common import (  # noqa: F401
        LIBRARY_ROOTS,
        REPLACED_PREFIX,
        SHARE_ARC,
        _MAX_MEMBER_BYTES,
        _MAX_MTIME,
        _MAX_PATH_BYTES,
        _ROOT_DIRS,
        _ROOT_FILES,
        _WINDOWS_RESERVED,
        _columns,
        _ro_uri,
        _vacuum_copy,
    )
    from scripts.fixtures.fixture_db_rewrite import _rekordbox_ids, _rewrite_master_paths, _rewrite_state_paths  # noqa: F401
    from scripts.fixtures.fixture_export import cmd_export
    from scripts.fixtures.fixture_import import (  # noqa: F401
        _data_dir_problem,
        _install,
        _put_back_replaced,
        _remove,
        cmd_check,
        cmd_import,
    )
    from scripts.fixtures.fixture_paths import _anlz_sources, _duration_s, _state_files_for, _track_paths  # noqa: F401


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--data-dir", required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--ids", default="")
    e.add_argument("--pick", type=int, default=6)
    e.add_argument("--max-audio-mb", type=float, default=400)
    e.add_argument("--with-stems", action="store_true")
    e.add_argument(
        "--allow-unanalyzed",
        action="store_true",
        help="let --ids name tracks with no anlz-cache entry (tests only; publish never passes it)",
    )
    i = sub.add_parser("import")
    i.add_argument("--zip", required=True)
    i.add_argument("--data-dir", required=True)
    i.add_argument("--force", action="store_true")
    c = sub.add_parser("check", help="validate a bundle exactly as import would, writing nothing")
    c.add_argument("--zip", required=True)
    a = ap.parse_args()
    return {"export": cmd_export, "import": cmd_import, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
