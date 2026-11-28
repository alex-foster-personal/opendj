"""Concurrent first calls to ensure_user_schema on one fresh library.

[if] several per-lane requests call ensure_user_schema at once on a fresh
database [then] every call succeeds and the position column exists once,
else stop (duplicate column name 500 on first library load).

-Claude
"""

from __future__ import annotations

import threading
from pathlib import Path

from apps.analysis import queue_user as user
from apps.analysis.store import open_conn

THREADS = 8
ROUNDS = 10


def _race_once(db: Path) -> list[BaseException]:
    open_conn(db).close()
    barrier = threading.Barrier(THREADS)
    errors: list[BaseException] = []

    def worker() -> None:
        conn = open_conn(db)
        try:
            barrier.wait()
            user.ensure_user_schema(conn)
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


def test_concurrent_first_calls_all_succeed(tmp_path: Path) -> None:
    for i in range(ROUNDS):
        db = tmp_path / f"lib{i}.db"
        errors = _race_once(db)
        assert errors == [], f"if ensure_user_schema races on a fresh db then broken: {errors!r}"
        conn = open_conn(db)
        assert user.user_schema_ready(conn)
        conn.close()
