"""Rewrite old float-list waveform rows in ``analysis`` to the packed form.

New rows are written packed (``apps.analysis.store._record_to_json``); rows
written before that keep float lists, which still read fine
(``apps.analysis_waveform.packed.expand_payload`` passes them through). This
pass shrinks them in place without re-running analysis: bumping the producer
version would have re-decoded every track.

Only ``record_json`` changes, and only its waveform lane payload; every other
column and every scalar a ``json_extract`` reads stay byte-identical in value.
A band whose floats do not decode back exactly stays a list.

Rewrites run in short ``BEGIN IMMEDIATE`` batches, like
:mod:`apps.analysis.retention`, so the pass never holds the writer lock long.
Each row is re-read inside its batch transaction, so a row the engine rewrote
meanwhile is packed from its new contents. ``dry_run`` counts and writes nothing.

CLI: ``python -m apps.analysis_waveform.packed_migrate <state.db> [--dry-run]``.
On a running engine the pass runs inside the engine
(``apps.webui.server.state_maintenance``).

-Claude
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from apps.analysis_waveform.packed import pack_record_lanes


class CFG:
    BATCH: int = 20
    BUSY_TIMEOUT_MS: int = 5000
    # A 70 s track's float row is about 225 KB, so size alone cannot pick old
    # rows (Fri 11 Dec: 72 short 1.6.0 rows were skipped at 300 KB). The
    # '"low":[' test finds rows still holding a float band; this only skips
    # rows too small to be worth a rewrite.
    MIN_BYTES: int = 20_000


@dataclass
class PackReport:
    dry_run: bool
    rows: int = 0
    bytes_before: int = 0
    bytes_after: int = 0

    def __str__(self) -> str:
        verb = "would pack" if self.dry_run else "packed"
        return (
            f"{verb} {self.rows} waveform rows, "
            f"{self.bytes_before / 1048576:.1f} MB -> {self.bytes_after / 1048576:.1f} MB"
        )


def _open(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(
        f"file:{db_path}?mode=rw", uri=True, isolation_level=None, timeout=CFG.BUSY_TIMEOUT_MS / 1000.0
    )
    conn.execute(f"PRAGMA busy_timeout = {CFG.BUSY_TIMEOUT_MS}")
    return conn


def packed_json(raw: str) -> str | None:
    """``raw`` with its waveform bands packed, or None when nothing changes."""
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not pack_record_lanes(data):
        return None
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def candidate_keys(db_path: Path) -> list[tuple[str, str, str]]:
    """Keys of rows big enough to hold float-list waveform bands (one table scan)."""
    conn = _open(Path(db_path))
    try:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis'").fetchone() is None:
            return []
        return [
            (str(s), str(b), str(v))
            for s, b, v in conn.execute(
                "SELECT stable_id, backend, backend_version FROM analysis "
                "WHERE length(CAST(record_json AS BLOB)) > ? AND instr(record_json, '\"waveform\"') > 0"
                " AND instr(record_json, '\"low\":[') > 0",
                (CFG.MIN_BYTES,),
            )
        ]
    finally:
        conn.close()


def pack_old_rows(
    db_path: Path,
    *,
    dry_run: bool = False,
    keys: list[tuple[str, str, str]] | None = None,
) -> PackReport:
    """Pack (or with ``dry_run`` only count) float-list waveform rows.

    ``keys`` limits the pass to those rows (the engine feeds a slice per tick);
    by default every candidate row is visited.
    """
    report = PackReport(dry_run=dry_run)
    if keys is None:
        keys = candidate_keys(db_path)
    if not keys:
        return report
    conn = _open(Path(db_path))
    try:
        for offset in range(0, len(keys), CFG.BATCH):
            batch = keys[offset : offset + CFG.BATCH]
            if not dry_run:
                conn.execute("BEGIN IMMEDIATE")
            try:
                for key in batch:
                    row = conn.execute(
                        "SELECT record_json FROM analysis WHERE stable_id = ? AND backend = ? AND backend_version = ?",
                        key,
                    ).fetchone()
                    if row is None:
                        continue
                    new = packed_json(row[0])
                    if new is None or len(new) >= len(row[0]):
                        continue
                    if not dry_run:
                        conn.execute(
                            "UPDATE analysis SET record_json = ? "
                            "WHERE stable_id = ? AND backend = ? AND backend_version = ?",
                            (new, *key),
                        )
                    report.rows += 1
                    report.bytes_before += len(row[0])
                    report.bytes_after += len(new)
                if not dry_run:
                    conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    finally:
        conn.close()
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    print(pack_old_rows(args.db, dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["CFG", "PackReport", "candidate_keys", "pack_old_rows", "packed_json"]
