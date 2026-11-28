"""Rekordbox present-set join, population, and sampling for the key fixture bundle."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path
from typing import Any

from apps.adapters.rekordbox.paths import is_streaming_path
from apps.equivalence.sources import read_rekordbox

from scripts.build_key_bundle_excerpts import _probe_duration_s
from scripts.build_key_bundle_support import (
    MIN_DURATION_S,
    BuildSpec,
    CopyRow,
    Denominators,
    PopulationRow,
    _is_parseable_rb_key,
    _nfc,
    _open_ro,
)


def _count_rekordbox(db_path: Path) -> dict[str, int]:
    conn = _open_ro(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "djmdContent" not in tables:
            raise SystemExit(f"[key-bundle] {db_path} has no djmdContent table")
        total = int(conn.execute("SELECT count(*) FROM djmdContent").fetchone()[0])
    except sqlite3.OperationalError as exc:
        raise SystemExit(f"[key-bundle] cannot read {db_path}: {exc}") from exc
    else:
        return {"djmd_content": total}
    finally:
        conn.close()


def _require_live_rekordbox(rekordbox: Path) -> None:
    if not rekordbox.exists():
        raise SystemExit(
            f"[key-bundle] rekordbox db not found: {rekordbox}. Place a decrypted "
            "master.plain.db of the live library (djmdContent in the thousands, "
            "FolderPath values that NFC-match copy-manifest orig_path) at "
            "$MDT_DATA_DIR/master.plain.db or this worktree's private-path-redacted "
            "and pass its sha256."
        )
    if rekordbox.stat().st_size == 0:
        raise SystemExit(
            f"[key-bundle] {rekordbox} is 0 bytes; refusing a placeholder. "
            "Need a decrypted live-library master.plain.db."
        )


def _present_from_rekordbox(
    spec: BuildSpec,
    by_orig: dict[str, CopyRow],
    den: Denominators,
) -> dict[str, Any]:
    present_by_rel: dict[str, Any] = {}
    n_non_streaming = 0
    n_rb_key = 0
    n_rb_joined = 0
    n_present = 0
    for rb in read_rekordbox(spec.rekordbox):
        if is_streaming_path(rb.path):
            continue
        n_non_streaming += 1
        if not _is_parseable_rb_key(rb.key_raw):
            continue
        n_rb_key += 1
        orig = _nfc(rb.path)
        copy = by_orig.get(orig) if orig else None
        if copy is None:
            den.bump_unmatched("rb_not_in_copy_manifest")
            continue
        n_rb_joined += 1
        src = spec.audio_root / copy.rel
        if not src.is_file():
            den.bump_unmatched("rb_audio_missing")
            continue
        n_present += 1
        duration = float(rb.length_raw) if rb.length_raw else None
        if duration is None or duration <= 0:
            duration = _probe_duration_s(src)
        if duration is None:
            den.bump_drop("no_duration")
            continue
        present_by_rel[copy.rel] = {
            "rb": rb,
            "copy": copy,
            "src": src,
            "duration_s": float(duration),
        }
    den.counts["djmd_non_streaming"] = n_non_streaming
    den.counts["djmd_parseable_key"] = n_rb_key
    den.counts["rb_joined_copy_manifest"] = n_rb_joined
    den.counts["present"] = n_present
    if n_present == 0 and not spec.allow_tiny:
        raise SystemExit(
            f"[key-bundle] 0 FolderPath values resolve to a real file under "
            f"{spec.audio_root}. Refusing to stage an empty bundle. The pruned "
            "fixture at /opt/mdt-fixtures/rekordbox/master.plain.db is not a "
            "library."
        )
    return present_by_rel


def _population_from_present(
    spec: BuildSpec,
    present_by_rel: dict[str, Any],
    mik_winners: dict[str, dict[str, Any]],
    den: Denominators,
) -> list[PopulationRow]:
    population: list[PopulationRow] = []
    for rel, found in present_by_rel.items():
        mik = mik_winners.get(rel)
        if mik is None:
            den.bump_unmatched("present_no_mik")
            continue
        song = mik["song"]
        rb = found["rb"]
        copy = found["copy"]
        duration_s = found["duration_s"]
        if duration_s < MIN_DURATION_S and not spec.allow_tiny:
            den.bump_drop("too_short")
            continue
        population.append(
            PopulationRow(
                stable_id=str(rb.content_id),
                orig_path=copy.orig_path,
                rel=copy.rel,
                src_path=found["src"],
                duration_s=duration_s,
                rb_scale_name=str(rb.key_raw),
                mik_camelot=str(song["main_key"]).strip(),
                mik_row_id=str(mik["row_id"]),
                mik_tier=str(mik["tier"]),
                mik_confidence=mik["confidence"],
            )
        )
    population.sort(key=lambda row: row.stable_id)
    return population


def _sample_population(
    population: list[PopulationRow],
    spec: BuildSpec,
    den: Denominators,
) -> tuple[list[PopulationRow], bool]:
    den.counts["population_present_rb_mik"] = len(population)
    if len(population) > spec.sample_size:
        sampled = random.Random(spec.seed).sample(population, spec.sample_size)
        sampled.sort(key=lambda row: row.stable_id)
        sampled_flag = True
    else:
        sampled = population
        sampled_flag = False
    den.counts["sample_size_requested"] = spec.sample_size
    den.counts["n_sampled"] = len(sampled)
    den.counts["sampled"] = sampled_flag
    den.counts["seed"] = spec.seed
    return sampled, sampled_flag
