"""No Mixxx-derived (GPL-2.0-or-later) controller asset is tracked outside docs (OSSPUB-17061).

[if] a Mixxx-derived controller asset is tracked outside docs [then] the suite fails, [else stop].

Mixxx controller mappings are GPL; this tree is Apache 2.0. Issue #16971 moved every file that
names a Mixxx mapping as its SOURCE to the private GPL line (opendj-labs, branch
af--mixxx-derived-archive). This guard keeps it that way. It flags source claims only, so a
clean-room map that says Mixxx was NOT used, or a comparison note about Mixxx behaviour, passes.

Regression lines:
  - [if] a tracked file outside docs carries a Mixxx ingest footnote, a `"mixxx_gpl": true` key,
    a "transcribed from the community Mixxx" line or a `[Mixxx]` source tag [then] broken
  - [if] a Mixxx controller preset (`*.midi.xml`) or controller script is tracked, other than the
    hand-written import fixture [then] broken
  - [if] the markers stop matching the text the removed files carried [then] the guard guards
    nothing, so the positive controls fail
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.requirement("OSSPUB-17061")

REPO = Path(__file__).resolve().parents[2]

#: Prose records may describe what was removed and why; they carry no mapping data.
DOC_PREFIXES: tuple[str, ...] = ("docs/", "specs/", "app_docs/", ".planning/")
#: Allowlist of non-doc paths. Empty on purpose; add one only with a reason in the PR.
ALLOWED_PATHS: frozenset[str] = frozenset()
#: Written by hand from the public preset format for the Mixxx LIBRARY importer test; its header
#: says nothing was copied (go-public review, Thu 26 Nov 2026).
HAND_WRITTEN_PRESET_FIXTURE = "tests/webui/fixtures/midi/mixxx-minimal.midi.xml"

SOURCE_CLAIMS: tuple[re.Pattern[str], ...] = (
    re.compile(r"Ingested from Mixxx controller mapping"),
    re.compile(r'^\s*"mixxx_gpl"\s*:\s*true', re.MULTILINE),
    re.compile(r"\btranscribed\s+from\s+the\s+(?:\*\s+)?community\s+(?:\*\s+)?Mixxx", re.IGNORECASE),
    re.compile(r"^\s*(?:\*|//|#)\s*\[(?:Mixxx|S\d+)\]\s+(?:Community-verified\s+)?Mixxx\b", re.MULTILINE),
    re.compile(r"^\s*(?:\*|//|#)\s*\[Mixxx\]\s+\S+.*\.midi\.xml", re.MULTILINE),
    re.compile(r"Mixxx ingest - refine coords"),
    re.compile(r'"mixxx_script_bindings"\s*:'),
)
PRESET_FILE = re.compile(r"(?:\.midi\.xml|[Mm]ixxx[^/]*\.scripts?\.js)$")
SELF = "tests/quality/test_no_mixxx_derived_files.py"


def _tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout.decode()
    return [p for p in out.split("\0") if p]


def _in_scope(path: str) -> bool:
    return path != SELF and path not in ALLOWED_PATHS and not path.startswith(DOC_PREFIXES)


def _claims_mixxx_source(text: str) -> bool:
    return any(p.search(text) for p in SOURCE_CLAIMS)


def test_no_tracked_file_claims_a_mixxx_mapping_as_its_source() -> None:
    """[if] a tracked file outside docs claims a Mixxx mapping as its source [then] this fails, [else stop]."""
    offenders: list[str] = []
    for path in _tracked_files():
        if not _in_scope(path):
            continue
        full = REPO / path
        if not full.is_file() or full.stat().st_size > 5_000_000:
            continue
        raw = full.read_bytes()
        if b"ixxx" not in raw and b"IXXX" not in raw:
            continue
        if _claims_mixxx_source(raw.decode("utf-8", errors="ignore")):
            offenders.append(path)
    assert offenders == [], (
        "Mixxx-derived (GPL) files belong on opendj-labs only (issue #16971); "
        f"move or rewrite from the manufacturer chart: {offenders}"
    )


def test_no_mixxx_controller_preset_or_script_is_tracked() -> None:
    """[if] a Mixxx controller preset or script is tracked [then] this fails, [else stop]."""
    presets = [
        p for p in _tracked_files() if _in_scope(p) and PRESET_FILE.search(p) and p != HAND_WRITTEN_PRESET_FIXTURE
    ]
    assert presets == [], f"Mixxx presets and scripts are GPL; keep them off main: {presets}"


@pytest.mark.parametrize(
    "removed_text",
    [
        "# Allen&Heath Xone K2 diagram footnotes\n\nIngested from Mixxx controller mapping (GPL-2.0-or-later).\n",
        '{\n  "device": "x",\n  "mixxx_gpl": true,\n}',
        " * records the search). Every wire below is transcribed from the community Mixxx mapping\n",
        " * HINTS. Every wire below is transcribed from the\n * community Mixxx mapping Numark-Mixstream-Pro.midi.xml\n",
        " *   [Mixxx] DJ-Tech Kontrol One.midi.xml and DJ-Tech-Kontrol-One-scripts.js (GPL-2.0-or-later),\n",
        " *   [S4] Community-verified Mixxx mapping built from Reloop's official MIDI\n",
        '      "notes": "[back] Mixxx ingest - refine coords against plate"',
        '  "mixxx_script_bindings": [],',
    ],
)
def test_positive_control_markers_match_the_removed_files(removed_text: str) -> None:
    """[if] a line from a removed Mixxx-derived file is checked [then] it is flagged, [else stop]."""
    assert _claims_mixxx_source(removed_text)


@pytest.mark.parametrize(
    "clean_room_text",
    [
        " * Clean room: Mixxx (GPL) was read only to cross-check channels, never as a wire source.\n",
        ' * is marked `"mixxx_gpl": true`. Neither is a source of wires.\n',
        " * Nothing was copied from Mixxx or from tools/deck-diagrams/devices/x/midi.json.\n",
        "// Mixxx's Replay Gain default is -6 dB; we mimic it.\n",
    ],
)
def test_negative_control_clean_room_notes_pass(clean_room_text: str) -> None:
    """[if] a clean-room note mentions Mixxx only as a cross-check [then] it passes, [else stop]."""
    assert not _claims_mixxx_source(clean_room_text)
