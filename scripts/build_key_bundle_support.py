"""Shared types and vendor-db / copy-manifest join helpers for the key fixture bundle."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from apps.analysis_key import canon
from apps.mik.match import basename_key

LANE = "key"
BUILDER_VERSION = "1.0.0"
DEFAULT_VERSION = "v1"
DEFAULT_SEED = 20260910
DEFAULT_SAMPLE_SIZE = 200
MIN_DJMD_CONTENT = 100

EXCERPT_S = 60.0
GUARD_S = 2.0
START_FRACTION = 0.25
SAMPLE_RATE = 44100
MIN_PEAK_DBFS = -40.0
MIN_DURATION_S = EXCERPT_S  # cannot fit a 60 s excerpt even centered

RB_SENTINEL = "All"
MIK_SENTINELS = frozenset({"", "0"})


@dataclass
class CopyRow:
    orig_path: str
    rel: str
    basename: str
    size: int | None


@dataclass
class PopulationRow:
    stable_id: str
    orig_path: str
    rel: str
    src_path: Path
    duration_s: float
    rb_scale_name: str
    mik_camelot: str
    mik_row_id: str
    mik_tier: str
    mik_confidence: float | None
    audio_payload_sha256: str = ""


@dataclass
class Denominators:
    counts: dict[str, Any] = field(default_factory=dict)
    unmatched: dict[str, int] = field(default_factory=dict)
    drops: dict[str, int] = field(default_factory=dict)

    def bump_unmatched(self, reason: str) -> None:
        self.unmatched[reason] = self.unmatched.get(reason, 0) + 1

    def bump_drop(self, reason: str) -> None:
        self.drops[reason] = self.drops.get(reason, 0) + 1


@dataclass(frozen=True)
class BuildSpec:
    version: str
    rekordbox: Path
    mik_windows: Path
    audio_root: Path
    copy_manifest: Path
    out: Path
    seed: int = DEFAULT_SEED
    sample_size: int = DEFAULT_SAMPLE_SIZE
    allow_tiny: bool = False
    mik_macos: Path | None = None


def _nfc(value: str | None) -> str | None:
    if not value:
        return None
    return unicodedata.normalize("NFC", value)


def _is_parseable_rb_key(scale_name: str | None) -> bool:
    if not scale_name or scale_name == RB_SENTINEL:
        return False
    try:
        canon.from_rekordbox_scale_name(scale_name)
    except ValueError:
        return False
    return True


def _is_parseable_mik_key(main_key: str | None) -> bool:
    if main_key is None or main_key.strip() in MIK_SENTINELS:
        return False
    try:
        canon.from_mik_camelot(main_key.strip())
    except ValueError:
        return False
    return True


def load_copy_manifest(path: Path) -> list[CopyRow]:
    rows: list[CopyRow] = []
    with path.open(encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line:
                continue
            data = json.loads(line)
            orig = _nfc(data.get("orig_path"))
            rel = data.get("rel")
            if not orig or not rel:
                continue
            rows.append(
                CopyRow(
                    orig_path=orig,
                    rel=str(rel),
                    basename=str(data.get("basename") or Path(rel).name),
                    size=int(data["size"]) if data.get("size") is not None else None,
                )
            )
    return rows


def _index_copy_manifest(
    rows: list[CopyRow],
) -> tuple[dict[str, CopyRow], dict[str, list[CopyRow]], dict[str, CopyRow]]:
    by_orig: dict[str, CopyRow] = {}
    by_base: dict[str, list[CopyRow]] = {}
    by_rel: dict[str, CopyRow] = {}
    for row in rows:
        by_orig[row.orig_path] = row
        by_rel[row.rel.replace("\\", "/")] = row
        key = basename_key(row.basename.replace("\\", "/"))
        if key:
            by_base.setdefault(key, []).append(row)
    return by_orig, by_base, by_rel


def _rel_from_windows_mik_file(file_path: str | None) -> str | None:
    """`C:\\mik-run-...\\audio\\<dir>\\<file>` -> `<dir>/<file>`, matching copy-manifest.rel.

    Basename alone is not unique in this corpus (measured 586 ambiguous of 1470).
    The Windows store's File column keeps the hashed directory the copy used.
    """
    if not file_path:
        return None
    normalised = str(file_path).replace("\\", "/")
    marker = "/audio/"
    idx = normalised.find(marker)
    if idx < 0:
        return None
    rel = normalised[idx + len(marker) :]
    return rel or None


def _open_ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only=1")
    return conn


def _refuse_tiny_rekordbox(db_path: Path, n_content: int, *, allow_tiny: bool) -> None:
    if allow_tiny:
        return
    if n_content < MIN_DJMD_CONTENT:
        raise SystemExit(
            f"[key-bundle] {db_path} has {n_content} djmdContent rows "
            f"(need >= {MIN_DJMD_CONTENT}). That is the pruned test-shape "
            "fixture, not a live library. Place a decrypted master.plain.db of "
            "the live library at $MDT_DATA_DIR/master.plain.db (or this "
            "worktree's private-path-redacted) and pass its sha256. Tests may "
            "pass --allow-tiny."
        )


def read_mik_windows(db_path: Path) -> list[dict[str, Any]]:
    """Windows MIKStore ``Song`` rows. Schema is not the macOS ZSONG store."""
    if not db_path.exists():
        raise SystemExit(f"[key-bundle] Windows MIK store not found: {db_path}")
    if db_path.stat().st_size == 0:
        raise SystemExit(f"[key-bundle] Windows MIK store is 0 bytes: {db_path}")
    conn = _open_ro(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "Song" not in tables:
            raise SystemExit(f"[key-bundle] {db_path} has no Song table; not a Windows MIKStore")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(Song)")}
        if "MainKey" not in cols:
            raise SystemExit(f"[key-bundle] {db_path} Song has no MainKey column")
        # Windows MIKStore.Song.Id is TEXT (NHibernate GUID). Tests may use
        # INTEGER SongId. Never int() the value.
        id_col = "Id" if "Id" in cols else ("SongId" if "SongId" in cols else "rowid")
        file_col = "File" if "File" in cols else "NULL"
        artist_col = "ArtistName" if "ArtistName" in cols else "NULL"
        title_col = "SongName" if "SongName" in cols else "NULL"
        conf_col = "MainKeyConfidence" if "MainKeyConfidence" in cols else "NULL"
        sql = (
            f"SELECT {id_col} AS row_id, {file_col} AS file_path, "
            f"{artist_col} AS artist, {title_col} AS title, "
            f"MainKey AS main_key, {conf_col} AS confidence FROM Song"
        )
        return [dict(r) for r in conn.execute(sql).fetchall()]
    except sqlite3.OperationalError as exc:
        raise SystemExit(f"[key-bundle] cannot read {db_path}: {exc}") from exc
    finally:
        conn.close()


def _win_basename_key(path: str | None) -> str | None:
    if not path:
        return None
    normalised = path.replace("\\", "/")
    return basename_key(normalised)


def _match_mik_to_copy(
    songs: list[dict[str, Any]],
    by_orig: dict[str, CopyRow],
    by_base: dict[str, list[CopyRow]],
    by_rel: dict[str, CopyRow],
    den: Denominators,
) -> dict[str, dict[str, Any]]:
    """rel -> winning MIK song. Ambiguous / collisions get no id, counted."""

    candidates_by_rel: dict[str, list[tuple[int, float, str, dict[str, Any], str]]] = {}
    # tuple is (tier_rank, -confidence, row_id, song, tier) for sort
    for song in songs:
        main_key = song.get("main_key")
        if not _is_parseable_mik_key(main_key):
            den.bump_unmatched("mik_no_key")
            continue
        file_path = song.get("file_path")
        nfc_file = _nfc(str(file_path).replace("\\", "/")) if file_path else None
        row_id = str(song["row_id"])
        conf = float(song["confidence"]) if song.get("confidence") is not None else 0.0
        matched: list[tuple[CopyRow, str]] = []
        if nfc_file and nfc_file in by_orig:
            matched.append((by_orig[nfc_file], "exact_path"))
        else:
            rel = _rel_from_windows_mik_file(str(file_path) if file_path else None)
            if rel and rel in by_rel:
                matched.append((by_rel[rel], "windows_rel"))
            else:
                bkey = _win_basename_key(str(file_path) if file_path else None)
                hits = by_base.get(bkey or "", [])
                if len(hits) == 1:
                    matched.append((hits[0], "basename"))
                elif len(hits) > 1:
                    den.bump_unmatched("mik_ambiguous_basename")
                    continue
        if not matched:
            den.bump_unmatched("mik_no_candidate")
            continue
        copy_row, tier = matched[0]
        tier_rank = {"exact_path": 0, "windows_rel": 1, "basename": 2}[tier]
        candidates_by_rel.setdefault(copy_row.rel, []).append((tier_rank, -conf, row_id, song, tier))

    winners: dict[str, dict[str, Any]] = {}
    for rel, cands in candidates_by_rel.items():
        cands.sort()
        best = cands[0]
        if len(cands) > 1:
            # several-MIK-to-one-track: keep best, count the rest
            for _extra in cands[1:]:
                den.bump_unmatched("mik_lost_collision")
        winners[rel] = {
            "song": best[3],
            "tier": best[4],
            "confidence": -best[1],
            "row_id": best[2],
        }
    return winners


def _macos_mik_side_counts(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {
            "placed": False,
            "path": None,
            "n_zsong": "NOT MEASURED",
            "reason": "Collection10.mikdb was not placed on this host",
        }
    if not path.exists():
        return {
            "placed": False,
            "path": str(path),
            "n_zsong": "NOT MEASURED",
            "reason": f"{path} does not exist",
        }
    from apps.equivalence.sources import read_mik

    rows = read_mik(path)
    parseable = sum(1 for r in rows if _is_parseable_mik_key(r.key_camelot))
    return {
        "placed": True,
        "path": str(path),
        "n_zsong": len(rows),
        "n_parseable_key": parseable,
    }
