"""Release SBOM identity: inventory stays tied to the exact source revision."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.release_sbom import (
    EXIT_FINDINGS,
    EXIT_OK,
    INVENTORY_SOURCE_PROP,
    SOURCE_REVISION_PROP,
    build_document,
    validate_document,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
KNOWN_REVISION = "a" * 40

MINIMAL_LOCK = """
version = 1

[[package]]
name = "demo-app"
version = "0.0.1"
source = { editable = "." }

[[package]]
name = "alpha-lib"
version = "1.2.3"
source = { registry = "https://pypi.org/simple" }
"""


def _write_lock(tmp_path: Path, body: str = MINIMAL_LOCK) -> Path:
    lock = tmp_path / "uv.lock"
    lock.write_text(body, encoding="utf-8")
    return lock


@pytest.mark.requirement("TESTINFRA-14432")
def test_sbom_with_known_revision_records_revision_and_locators(tmp_path: Path) -> None:
    """[if] an SBOM is generated with a known revision [then] it records revision and purls, [else stop]."""
    lock = _write_lock(tmp_path)
    doc = build_document(revision=KNOWN_REVISION, lock_path=lock)
    assert not validate_document(doc)
    props = {p["name"]: p["value"] for p in doc["metadata"]["properties"]}
    assert props[SOURCE_REVISION_PROP] == KNOWN_REVISION
    assert props[INVENTORY_SOURCE_PROP].startswith("uv.lock#sha256=")
    assert all(component.get("purl") for component in doc["components"])


@pytest.mark.requirement("TESTINFRA-14432")
def test_sbom_generated_without_revision_refuses_to_build() -> None:
    """[if] an SBOM is generated without a revision [then] build refuses, [else stop]."""
    with pytest.raises(ValueError, match="source revision"):
        build_document(revision="", lock_path=REPO_ROOT / "uv.lock")


@pytest.mark.requirement("TESTINFRA-14432")
def test_sbom_package_entry_lacking_source_locator_fails_validation() -> None:
    """[if] an SBOM package entry lacks a source locator [then] validate names it, [else stop]."""
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "properties": [
                {"name": SOURCE_REVISION_PROP, "value": KNOWN_REVISION},
                {"name": INVENTORY_SOURCE_PROP, "value": "uv.lock#sha256=deadbeef"},
            ]
        },
        "components": [{"type": "library", "name": "alpha-lib", "version": "1.0.0"}],
    }
    problems = validate_document(doc)
    assert any("lacks purl source locator" in message for message in problems)


@pytest.mark.requirement("TESTINFRA-14432")
def test_validate_cli_rejects_sbom_without_source_revision(tmp_path: Path) -> None:
    """[if] an SBOM is generated without a revision property [then] validate exits 1, [else stop]."""
    path = tmp_path / "sbom.json"
    path.write_text(
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "specVersion": "1.5",
                "version": 1,
                "metadata": {"properties": []},
                "components": [{"type": "library", "name": "x", "version": "1", "purl": "pkg:pypi/x@1"}],
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [sys.executable, "-m", "scripts.release_sbom", "validate", str(path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == EXIT_FINDINGS
    assert SOURCE_REVISION_PROP in result.stderr


def test_generate_cli_writes_valid_sbom_for_fixture_lock(tmp_path: Path) -> None:
    lock = _write_lock(tmp_path)
    out = tmp_path / "out.json"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.release_sbom",
            "generate",
            "--revision",
            KNOWN_REVISION,
            "--lock",
            str(lock),
            "--out",
            str(out),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == EXIT_OK, result.stderr
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert not validate_document(doc)
