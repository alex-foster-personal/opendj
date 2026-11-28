from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

try:
    from scripts.fixtures.fixture_common import SHARE_ARC, _columns, _ro_uri
except ImportError:
    from fixture_common import SHARE_ARC, _columns, _ro_uri


def _track_paths(data: Path, state_db: Path) -> dict[str, tuple[Path, str]]:
    """Each live track's audio as the app itself resolves it on this machine: (file to read, stored path).

    Delegates to the production resolver, so a tombstoned location, another
    machine's location or a deleted track is never packed where the app would not
    play it. The file to read is the mapped path (path-map.json, share root) that
    deck load opens; the stored path is what the databases hold, which import
    rewrites. The path map is the selected library's own, as production loads it.
    Only tracks whose audio is on disk are returned.
    """
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from apps.shared.platform_paths import load_path_map
    from apps.shared.state.locations import local_audio_path_raw, mapped_audio_path_if_materialised

    pm = load_path_map(data)

    con = sqlite3.connect(_ro_uri(state_db), uri=True)
    try:
        sids = [r[0] for r in con.execute("SELECT stable_id FROM tracks WHERE deleted_at IS NULL")]
        paths = {}
        for sid in sids:
            raw, _source = local_audio_path_raw(con, sid, path_map=pm)
            mapped = mapped_audio_path_if_materialised(raw, path_map=pm) if raw is not None else None
            if raw is not None and mapped is not None:
                paths[sid] = (mapped, raw)
        return paths
    finally:
        con.close()


def _duration_s(state_db: Path, sid: str) -> float | None:
    con = sqlite3.connect(_ro_uri(state_db), uri=True)
    try:
        cols = _columns(con, "tracks")
        for c in ("duration_s", "duration_ms", "duration"):
            if c in cols:
                v = con.execute(f"SELECT {c} FROM tracks WHERE stable_id=?", (sid,)).fetchone()
                if v and v[0]:
                    return float(v[0]) / (1000.0 if c == "duration_ms" else 1.0)
        return None
    finally:
        con.close()


def _state_files_for(state_dir: Path, sids: set[str], with_stems: bool) -> list[Path]:
    out: list[Path] = []
    # Linked roots are followed (state/stems on an external disk is a supported
    # layout, see apps/stems/bundle_lock.py), each real directory only once so a
    # link back up the tree cannot loop.
    seen: set[tuple[int, int]] = set()
    for root, dirs, files in os.walk(state_dir, followlinks=True):
        st = os.stat(root)
        if (st.st_dev, st.st_ino) in seen:
            dirs[:] = []
            continue
        seen.add((st.st_dev, st.st_ino))
        rel_root = Path(root).relative_to(state_dir)
        if not with_stems and rel_root.parts[:1] == ("stems",):
            dirs[:] = []
            continue
        hit_dir = any(s in str(rel_root) for s in sids)
        out.extend(Path(root) / f for f in files if hit_dir or any(s in f for s in sids))
    return out


def _anlz_sources(data: Path, state_db: Path, sids: list[str]) -> dict[str, list[tuple[Path, str]]]:
    """stable_id -> [(ANLZ file on disk, its zip name)] for tracks whose rekordbox analysis is present.

    The backend's GET /anlz reads these raw files through AnalysisDataPath (the
    anlz-cache JSON alone is not enough), so a pack carries them. Only the
    share-relative /PIONEER/ form is portable: remote library mode maps it under
    MDT_CRATE_ROOT/pioneer-share on the importing machine.
    """
    plain = data / "master.plain.db"
    if not plain.exists():
        return {}
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from apps.shared.platform_paths import load_path_map, resolve_asset_path  # the app's own mapping and containment

    pm = load_path_map(data)  # the selected library's map, as for its audio

    scon = sqlite3.connect(_ro_uri(state_db), uri=True)
    pcon = sqlite3.connect(_ro_uri(plain), uri=True)
    out: dict[str, list[tuple[Path, str]]] = {}
    try:
        for sid in sids:
            row = scon.execute(
                "SELECT vendor_id FROM track_vendor_ids WHERE stable_id=? AND vendor='rekordbox' AND deleted_at IS NULL",
                (sid,),
            ).fetchone()
            if not row:
                continue
            adp = pcon.execute(
                "SELECT AnalysisDataPath FROM djmdContent WHERE ID=? AND rb_local_deleted=0", (str(row[0]),)
            ).fetchone()
            if not adp or not adp[0] or not adp[0].startswith("/PIONEER/"):
                continue
            dat = resolve_asset_path(adp[0], path_map=pm).resolved
            if dat is None or not dat.is_file():
                continue
            rel_dir = Path(adp[0].lstrip("/")).parent.as_posix()
            out[sid] = [(f, f"{SHARE_ARC}/{rel_dir}/{f.name}") for f in sorted(dat.parent.glob("ANLZ*")) if f.is_file()]
    finally:
        scon.close()
        pcon.close()
    return out
