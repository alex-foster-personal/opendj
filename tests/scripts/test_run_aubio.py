"""Regression tests for scripts/beatbench/run_aubio.py stale-marker cleanup (issue #13270).

Issue #7795 reworded the module docstring so the weekly refactor-scout regex no
longer matches ``WORKAROUNDS``. These tests pin the truthful build-time notes and
the decoded-WAV analyzer path so the obsolete workaround story is not exercised.

Acceptance (issue #13270; ``[then ⛔️]`` means the scenario must not occur):

- [if] the former workaround condition is exercised [then ⛔️]
- [if] aubio produces a normal result [then ⛔️]
- [if] aubio fails to run [then ⛔️]

This module does not install or import ``aubio`` (PEP 723-only). It inspects
source and parses AST only.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_AUBIO = REPO_ROOT / "scripts" / "beatbench" / "run_aubio.py"

SCOUT_STALE_MARKER = re.compile(
    r"(?<![\w-])(TODO|FIXME|HACK|XXX)(?![\w-])|\bwork-?arounds?\b",
    re.IGNORECASE,
)


def _run_aubio_source() -> str:
    return RUN_AUBIO.read_text(encoding="utf-8")


def test_run_aubio_carries_no_refactor_scout_stale_marker() -> None:
    """[if] run_aubio.py is scanned [then] no scout stale-marker token matches, [else stop]."""
    hits = [line for line in _run_aubio_source().splitlines() if SCOUT_STALE_MARKER.search(line)]
    assert hits == [], f"refactor-scout would still flag: {hits!r}"


def test_run_aubio_docstring_records_build_fixes_and_full_cflags() -> None:
    """[if] the module docstring is read [then] BUILD FIXES and both CFLAGS appear, [else stop]."""
    text = _run_aubio_source()
    assert "TWO BUILD FIXES" in text
    assert "-Wno-incompatible-function-pointer-types -Wno-int-conversion" in text


def test_scout_regex_positive_control_fires_on_legacy_wording() -> None:
    """[if] the scout regex is exercised [then] legacy WORKAROUNDS wording matches once, [else stop]."""
    legacy_line = "BUILDING THIS ON ARM64 MACOS NEEDS TWO WORKAROUNDS, both recorded here because"
    assert SCOUT_STALE_MARKER.search(legacy_line) is not None
    assert SCOUT_STALE_MARKER.search("TWO BUILD FIXES") is None


def test_build_analyzer_reads_decoded_wav_not_aubio_container_io() -> None:
    """[if] build_analyzer is inspected [then] it analyzes sf.read wav arrays only, [else stop]."""
    tree = ast.parse(_run_aubio_source(), filename=str(RUN_AUBIO))
    analyzer_nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "build_analyzer"]
    assert len(analyzer_nodes) == 1
    source_blob = ast.get_source_segment(_run_aubio_source(), analyzer_nodes[0]) or ""
    assert "sf.read" in source_blob
    assert "aubio.source" not in source_blob
    assert "tempo(" in source_blob


def test_pep723_block_declares_aubio_out_of_repo_venv_only() -> None:
    """[if] run_aubio dependencies are declared [then] they live in the PEP 723 block, [else stop]."""
    header = "\n".join(_run_aubio_source().splitlines()[:6])
    assert header.startswith("#!/usr/bin/env -S uv run --script")
    assert 'dependencies = ["aubio"' in header
