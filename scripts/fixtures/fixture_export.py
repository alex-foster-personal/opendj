from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

try:
    from scripts.fixtures.fixture_common import MANIFEST_VERSION, _vacuum_copy
    from scripts.fixtures.fixture_paths import _anlz_sources, _duration_s, _state_files_for, _track_paths
except ImportError:
    from fixture_common import MANIFEST_VERSION, _vacuum_copy  # type: ignore[no-redef]
    from fixture_paths import _anlz_sources, _duration_s, _state_files_for, _track_paths  # type: ignore[no-redef]


def cmd_export(a: argparse.Namespace) -> int:
    data = Path(a.data_dir).expanduser().resolve()
    state = data / "state"
    state_db = state / "state.db"
    if not state_db.exists():
        print(f"[FAIL] no state.db at {state_db}", file=sys.stderr)
        return 2
    paths = _track_paths(data, state_db)
    if a.ids:
        chosen = list(dict.fromkeys(s for s in a.ids.split(",") if s))  # a repeat would bundle a member twice
        if not chosen:
            print(f"[FAIL] --ids {a.ids!r} names no track", file=sys.stderr)
            return 2
        missing = [s for s in chosen if s not in paths]
        if missing:
            print(f"[FAIL] no playable audio for {missing}", file=sys.stderr)
            return 2
        # A pack promises full analysis, so a hand-picked track needs its ANLZ too.
        anlz = _anlz_sources(data, state_db, chosen)
        bare = [s for s in chosen if s not in anlz]
        if bare and not a.allow_unanalyzed:
            print(
                f"[FAIL] no rekordbox ANLZ files on disk for {bare}; analyze them first or pass --allow-unanalyzed",
                file=sys.stderr,
            )
            return 2
    else:
        playable = list(paths)
        anlz = _anlz_sources(data, state_db, playable)
        cands = []
        for sid in playable:
            p = paths[sid][0]
            if sid not in anlz:
                continue
            dur = _duration_s(state_db, sid) or 0
            score = 0 if 180 <= dur <= 480 else 1
            cands.append((score, p.stat().st_size, sid))
        cands.sort()
        chosen, total = [], 0
        for _, size, sid in cands:
            if len(chosen) >= a.pick:
                break
            if total + size > a.max_audio_mb * 1048576:
                continue
            chosen.append(sid)
            total += size
        if not chosen:
            print("[FAIL] no track has both audio and rekordbox ANLZ files on disk; pass --ids", file=sys.stderr)
            return 2
    out = Path(a.out).expanduser()
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        _vacuum_copy(state_db, t / "state.db")
        plain = data / "master.plain.db"
        if plain.exists():
            _vacuum_copy(plain, t / "master.plain.db")
        manifest: dict[str, Any] = {
            "version": MANIFEST_VERSION,
            "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "tracks": {},
            "state_files": [],
            "has_master_plain_db": plain.exists(),
            # zip name -> mtime: the anlz-cache entry is keyed on the ANLZ files' mtime
            "anlz_files": {},
        }
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z:
            z.write(t / "state.db", "state/state.db")
            if plain.exists():
                z.write(t / "master.plain.db", "master.plain.db")
            for sid in chosen:
                src, stored = paths[sid]
                arc = f"audio/{sid}{src.suffix.lower()}"
                z.write(src, arc)
                manifest["tracks"][sid] = {
                    "original_path": stored,
                    "bundle_path": arc,
                    "bytes": src.stat().st_size,
                    "anlz": [n for _, n in anlz.get(sid, [])],
                }
            for sid in chosen:
                for src, arc in anlz.get(sid, []):
                    z.write(src, arc)
                    manifest["anlz_files"][arc] = src.stat().st_mtime
            for f in _state_files_for(state, set(chosen), a.with_stems):
                arc = "state/" + f.relative_to(state).as_posix()
                z.write(f, arc)
                manifest["state_files"].append(arc)
            z.writestr("manifest.json", json.dumps(manifest, indent=1))
    mb = out.stat().st_size / 1048576
    print(f"[OK] {len(chosen)} tracks, {len(manifest['state_files'])} state files, {mb:.0f} MB -> {out}")
    for sid, row in manifest["tracks"].items():
        print(f"     {sid}  {Path(row['original_path']).name}")
    return 0
