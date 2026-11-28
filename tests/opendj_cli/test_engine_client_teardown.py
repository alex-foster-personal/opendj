"""Engine fixture stops every page and shell it handed out (issue #9628).

- [if] a dropped page outlives its engine [then] broken, [else stop].
- [if] a dropped shell outlives its engine [then] broken, [else stop].
- [if] stop_clients raises when the page already stopped cleanly [then] broken, [else stop].
- [if] stop() on a wedged thread stays silent [then] broken, [else stop].

-Claude
"""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from apps.webui.server.backend import InMemoryBackend
from tests.opendj_cli.conftest import PerformancePage
from tests.opendj_cli.engine_fixtures import _run_engine


def test_a_page_the_test_dropped_is_stopped_with_its_engine(tmp_path: Path) -> None:
    """[if] a dropped page outlives its engine [then] broken, [else stop]."""
    gen = _run_engine(tmp_path, InMemoryBackend())
    engine = next(gen)
    engine.page().start()
    page = engine._pages[0]
    try:
        gen.close()
        assert page._thread is None or not page._thread.is_alive()
    finally:
        if page._thread is not None and page._thread.is_alive():
            page.stop()


def test_a_dropped_shell_is_stopped_with_its_engine(tmp_path: Path) -> None:
    """[if] a dropped shell outlives its engine [then] broken, [else stop]."""
    gen = _run_engine(tmp_path, InMemoryBackend())
    engine = next(gen)
    engine.shell().start()
    shell = engine._shells[0]
    try:
        gen.close()
        assert shell._thread is None or not shell._thread.is_alive()
    finally:
        if shell._thread is not None and shell._thread.is_alive():
            shell.stop()


def test_stop_is_idempotent_after_the_test_already_stopped_it(tmp_path: Path) -> None:
    """[if] stop_clients raises when the page already stopped cleanly [then] broken, [else stop]."""
    gen = _run_engine(tmp_path, InMemoryBackend())
    engine = next(gen)
    page = engine.page()
    page.start()
    page.stop()
    gen.close()
    assert page._thread is None or not page._thread.is_alive()


def test_a_page_thread_that_will_not_exit_fails_stop_loudly() -> None:
    """[if] stop() on a wedged thread stays silent [then] broken, [else stop]."""
    hold = threading.Event()
    page = PerformancePage("http://127.0.0.1:1")
    page.stop_timeout_s = 0.1
    wedged = threading.Thread(target=hold.wait, name="wedged-page", daemon=True)
    wedged.start()
    page._thread = wedged
    try:
        with pytest.raises(AssertionError, match="HANG"):
            page.stop()
    finally:
        hold.set()
        wedged.join(timeout=5)
