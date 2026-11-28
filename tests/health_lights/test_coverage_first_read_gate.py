"""The first cached coverage read waits for the launch's library index before it measures (PERF-MON16 round 5).

At engine boot the page asks for ``GET /ingest/coverage?cached=true`` beside ``GET /tracks/index``. With no
measurement yet, the cached read measured the whole library in the request: 32 s on silver's 15k-track
library (past the page's 15 s timeout), and the library index beside it took 16 to 25 s against 4.6 s alone.

Regression one-liners:
  - [if] the first cached read measures before the first-read gate returns [then] broken, [else stop].
  - [if] readers arriving while it waits start a second measurement [then] broken, [else stop].
  - [if] the engine's coverage cache is not gated on the boot grace [then] broken, [else stop].
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from apps.webui.server import boot_grace as bg
from apps.webui.server.coverage_cache import CoverageCache
from apps.webui.server.routes import ingest_coverage_out

pytestmark = pytest.mark.requirement("PERF-15327")

#: Long enough for a reader that was going to measure at once to have done so.
SETTLE_S = 0.3


def test_the_first_cached_read_measures_only_after_the_gate_and_only_once() -> None:
    """[if] the first read measures before the gate, or two readers measure twice [then] broken, [else stop]."""
    grace = bg.BootGrace(bg.BOOT_GRACE_S)
    calls: list[int] = []

    def measure() -> dict[str, object]:
        calls.append(1)
        return {"on_disk": 1}

    cache = CoverageCache(first_read_gate=grace.wait)
    readings: list[Any] = []
    readers = [threading.Thread(target=lambda: readings.append(cache.read(measure))) for _ in range(3)]
    for reader in readers:
        reader.start()
    time.sleep(SETTLE_S)
    assert calls == [], "a cached read measured while the boot grace still held"
    grace.end()
    for reader in readers:
        reader.join(5.0)
    assert calls == [1], f"{len(calls)} measurements for three readers"
    assert [r.fields for r in readings] == [{"on_disk": 1}] * 3


def test_the_engine_gates_its_coverage_cache_on_the_boot_grace() -> None:
    """[if] the engine's coverage cache is not gated on the boot grace [then] broken, [else stop]."""
    grace = bg.BootGrace(bg.BOOT_GRACE_S)
    app: Any = SimpleNamespace(state=SimpleNamespace(boot_grace=grace))
    cache = ingest_coverage_out.cache_for(app)
    calls: list[int] = []
    reader = threading.Thread(target=lambda: cache.read(lambda: calls.append(1) or {"on_disk": 0}))
    reader.start()
    time.sleep(SETTLE_S)
    assert calls == []
    grace.end()
    reader.join(5.0)
    assert calls == [1]
