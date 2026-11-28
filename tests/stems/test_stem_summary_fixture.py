"""The frontend's StemTags fixture is what the real listing summarizer returns (STEM-48).

``apps/webui/frontend/tests/unit/stems-missing-states-render.test.mjs`` renders
the browser Stems column from
``apps/webui/frontend/tests/fixtures/stem-summaries-captured.json``. This module
verifies checksum-locked bundles under ``tests/fixtures/stems/summary-capture/``
(captured from a real ``stem_bundle_worker.py`` htdemucs separation run),
runs the production reader ``apps.stems.artifacts.summarize_stem_bundle`` on
each, and compares the answers with that file, so the frontend tests cannot stay
green against a summary shape the server no longer emits.

* [if] a bundle with all four parts is on disk [then] the summary is ``ready``
  with each group's bytes and parts
* [if] no bundle exists [then] the summary is ``none``
* [if] the manifest is unreadable [then] the summary is ``invalid`` with the reason
* [if] every listed stem file is gone [then] the summary is ``invalid``
  naming those files
* [if] one stem file is gone [then] only that group is empty

[if] summarizer output drifts from the frontend fixture [then] this fails, [else stop].
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from apps.stems import artifacts

pytestmark = pytest.mark.requirement("STEM-48")

FIXTURE = Path(__file__).resolve().parents[2] / "apps/webui/frontend/tests/fixtures/stem-summaries-captured.json"
BUNDLES = Path(__file__).resolve().parents[1] / "fixtures/stems/summary-capture"
MANIFEST = BUNDLES / "fixture-manifest.json"

SCENARIOS: dict[str, str] = {
    "ready": "sid-ready",
    "none": "sid-none",
    "invalid": "sid-invalid",
    "all_files_missing": "sid-all-missing",
    "drums_missing": "sid-drums-missing",
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify_bundle_checksums() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for rel, expected in manifest["files"].items():
        path = BUNDLES / rel
        assert path.is_file(), f"missing captured bundle file: {rel}"
        assert _sha256_file(path) == expected, f"checksum drift: {rel}"


@pytest.fixture(autouse=True)
def _fresh_summary_cache():
    artifacts._STEM_SUMMARY_CACHE.clear()
    yield
    artifacts._STEM_SUMMARY_CACHE.clear()


def _stems_dir(tmp_path: Path) -> Path:
    _verify_bundle_checksums()
    stems_dir = tmp_path / "stems"
    stems_dir.mkdir()
    for name, stable_id in SCENARIOS.items():
        if name == "none":
            continue
        shutil.copytree(BUNDLES / stable_id, stems_dir / stable_id)
    return stems_dir


def _summaries(stems_dir: Path) -> dict[str, Any]:
    return {name: artifacts.summarize_stem_bundle(sid, stems_dir=stems_dir) for name, sid in SCENARIOS.items()}


def test_frontend_fixture_is_what_the_summarizer_returns(tmp_path: Path) -> None:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    fixture.pop("_provenance")
    assert _summaries(_stems_dir(tmp_path)) == fixture
