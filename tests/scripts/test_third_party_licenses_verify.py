"""OSSPUB-05: Python inventory and verify() checks for bundled license files.

[if] verify() accepts a payload whose license inventory is incomplete [then] this file goes red, [else stop].

Moved from test_third_party_licenses.py so each module stays under 600 lines.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from scripts.license_verify import ECOSYSTEMS, verify_bundled_licenses
from scripts.third_party_licenses import (
    PYTHON_SITES_RELATIVE,
    Cat,
    Component,
    LicenseInventoryError,
    flag_report,
    python_components,
    render_licenses,
)

pytestmark = pytest.mark.requirement("OSSPUB-05")


def _write_dist_info(site: Path, name: str, license_text: str) -> None:
    dist_info = site / f"{name}-1.0.dist-info"
    (dist_info / "licenses").mkdir(parents=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.4\nName: {name}\nVersion: 1.0\nLicense-Expression: MIT\nLicense-File: LICENSE\n",
        encoding="utf-8",
    )
    (dist_info / "RECORD").write_text(f"{dist_info.name}/licenses/LICENSE,,\n", encoding="utf-8")
    (dist_info / "licenses" / "LICENSE").write_text(license_text, encoding="utf-8")


def _write_all_python_sites(payload: Path, *, skip: str | None = None) -> None:
    """Stage a minimal dist-info under every configured Python site but `skip`."""
    for i, relative in enumerate(PYTHON_SITES_RELATIVE):
        if relative == skip:
            continue
        _write_dist_info(payload / relative, f"demo-pkg-{i}", f"DEMO LICENSE TEXT {i}")


def test_python_inventory_reads_the_staged_dist_info(tmp_path: Path) -> None:
    _write_all_python_sites(tmp_path)
    components = python_components(tmp_path)
    assert sorted(c.name for c in components) == [f"demo-pkg-{i}" for i in range(len(PYTHON_SITES_RELATIVE))]
    assert components[0].license == "MIT"
    assert components[0].license_texts


def test_python_inventory_collects_a_vendored_native_license_outside_dist_info(tmp_path: Path) -> None:
    """Codex P1 (PR #4853): soundfile ships libsndfile with its COPYING under _soundfile_data/, not .dist-info."""
    _write_all_python_sites(tmp_path)
    site = tmp_path / PYTHON_SITES_RELATIVE[0]
    dist_info = site / "demo-pkg-0-1.0.dist-info"
    (site / "demo_pkg/_data").mkdir(parents=True)
    (site / "demo_pkg/_data/COPYING").write_text("VENDORED LGPL TEXT", encoding="utf-8")
    (site / "demo_pkg/license.py").write_text("LICENSE_URL = 'x'", encoding="utf-8")
    record = dist_info / "RECORD"
    record.write_text(
        record.read_text(encoding="utf-8") + "demo_pkg/_data/COPYING,,\ndemo_pkg/license.py,,\n", encoding="utf-8"
    )
    demo = next(c for c in python_components(tmp_path) if c.name == "demo-pkg-0")
    assert ("demo_pkg/_data/COPYING", "VENDORED LGPL TEXT") in demo.license_texts
    assert ("LICENSE", "DEMO LICENSE TEXT 0") in demo.license_texts, "control: the dist-info text is still collected"
    assert all(not name.endswith(".py") for name, _ in demo.texts), (
        "control: a license-named module is not a license text"
    )
    vendored = next(c for c in python_components(tmp_path) if c.name == "demo-pkg-0 vendored demo_pkg/_data/COPYING")
    assert vendored.license == "" and vendored.category == Cat.UNKNOWN, (
        "a vendored text is never given the wrapper's license"
    )
    assert "demo-pkg-0 vendored" in flag_report([demo, vendored]).split("## License identified but no license text")[0]


def test_python_inventory_refuses_a_payload_with_no_site(tmp_path: Path) -> None:
    with pytest.raises(LicenseInventoryError):
        python_components(tmp_path)


@pytest.mark.parametrize("missing_site", PYTHON_SITES_RELATIVE)
def test_python_inventory_refuses_one_missing_site_even_with_another_present(tmp_path: Path, missing_site: str) -> None:
    """Sol P1 (PR #4853): a missing site must not be silently excused by another existing one."""
    _write_all_python_sites(tmp_path, skip=missing_site)
    with pytest.raises(LicenseInventoryError, match=re.escape(missing_site)):
        python_components(tmp_path)


def test_python_inventory_refuses_a_site_with_no_measurable_distribution(tmp_path: Path) -> None:
    """An existing but empty site is unmeasurable, not zero components by design."""
    _write_all_python_sites(tmp_path)
    empty_site = tmp_path / PYTHON_SITES_RELATIVE[0]
    for entry in empty_site.iterdir():
        shutil.rmtree(entry)
    with pytest.raises(LicenseInventoryError):
        python_components(tmp_path)


def _good_payload(payload: Path) -> None:
    """A payload whose inventory comes from the REAL renderer, one licensed component per ecosystem."""
    payload.mkdir(parents=True, exist_ok=True)
    components = [
        Component(eco, f"{eco}-pkg", "1.0", "MIT", texts=[("LICENSE", f"{eco.upper()} LICENSE " + "x" * 30_000)])
        for eco in ECOSYSTEMS
    ]
    (payload / "THIRD-PARTY-LICENSES.txt").write_text(render_licenses(components), encoding="utf-8")
    (payload / "NOTICE").write_text("notice", encoding="utf-8")
    (payload / "LICENSE").write_text("license", encoding="utf-8")


def test_verify_accepts_a_complete_payload(tmp_path: Path) -> None:
    _good_payload(tmp_path)
    verify_bundled_licenses(tmp_path)


@pytest.mark.parametrize("missing", ["THIRD-PARTY-LICENSES.txt", "NOTICE", "LICENSE"])
def test_verify_fires_when_a_file_is_missing_or_empty(tmp_path: Path, missing: str) -> None:
    """Control: the same checker that accepts the good payload must reject each break."""
    _good_payload(tmp_path)
    (tmp_path / missing).unlink()
    with pytest.raises(LicenseInventoryError):
        verify_bundled_licenses(tmp_path)
    (tmp_path / missing).write_text("", encoding="utf-8")
    with pytest.raises(LicenseInventoryError):
        verify_bundled_licenses(tmp_path)


def test_verify_fires_when_an_ecosystem_is_missing_or_the_file_is_a_stub(tmp_path: Path) -> None:
    _good_payload(tmp_path)
    inventory = tmp_path / "THIRD-PARTY-LICENSES.txt"
    inventory.write_text(inventory.read_text(encoding="utf-8").replace("[rust]", "[none]"), encoding="utf-8")
    with pytest.raises(LicenseInventoryError):
        verify_bundled_licenses(tmp_path)
    inventory.write_text("[python] [javascript] [rust] [bundled]", encoding="utf-8")
    with pytest.raises(LicenseInventoryError, match="chars"):
        verify_bundled_licenses(tmp_path)


def test_verify_rejects_a_padded_stub_that_carries_only_the_markers(tmp_path: Path) -> None:
    """Sol P1 (PR #4853 r4171176565): four ecosystem markers plus padding are not an inventory."""
    _good_payload(tmp_path)
    stub = "".join(f"{n} [{eco}] -- MIT\n" for n, eco in enumerate(ECOSYSTEMS)) + "x" * 200_000
    (tmp_path / "THIRD-PARTY-LICENSES.txt").write_text(stub, encoding="utf-8")
    with pytest.raises(LicenseInventoryError, match="component records"):
        verify_bundled_licenses(tmp_path)


def test_verify_rejects_a_declared_count_that_does_not_match_the_records(tmp_path: Path) -> None:
    _good_payload(tmp_path)
    inventory = tmp_path / "THIRD-PARTY-LICENSES.txt"
    inventory.write_text(
        inventory.read_text(encoding="utf-8").replace("Components: 4", "Components: 5"), encoding="utf-8"
    )
    with pytest.raises(LicenseInventoryError, match="declares 5"):
        verify_bundled_licenses(tmp_path)


def test_verify_rejects_a_component_whose_license_text_was_not_rendered(tmp_path: Path) -> None:
    _good_payload(tmp_path)
    inventory = tmp_path / "THIRD-PARTY-LICENSES.txt"
    inventory.write_text(
        inventory.read_text(encoding="utf-8").replace("Applies to: rust-pkg 1.0", "Applies to: ?"), encoding="utf-8"
    )
    with pytest.raises(LicenseInventoryError, match="rust-pkg"):
        verify_bundled_licenses(tmp_path)


def test_verify_rejects_attribution_lines_whose_license_bodies_were_dropped(tmp_path: Path) -> None:
    """Sol P1 (PR #4853 r4171573252): an `Applies to:` header with no body under it is not a license text."""
    _good_payload(tmp_path)
    inventory = tmp_path / "THIRD-PARTY-LICENSES.txt"
    gutted = re.sub(r"(Applies to: .*\n={78}\n)[^=]*", r"\1\n", inventory.read_text(encoding="utf-8"))
    inventory.write_text(gutted + "x" * 200_000, encoding="utf-8")
    with pytest.raises(LicenseInventoryError, match="no rendered license text"):
        verify_bundled_licenses(tmp_path)


def test_verify_matches_attribution_on_whole_member_labels(tmp_path: Path) -> None:
    """`foo 1.0` is not attributed by a block that applies only to `barfoo 1.0` (Grok/Codex P2, PR #4853)."""
    components = [
        Component(eco, f"{eco}-pkg", "1.0", "MIT", texts=[("LICENSE", f"{eco} " + "x" * 30_000)]) for eco in ECOSYSTEMS
    ] + [Component("python", "barfoo", "1.0", "MIT", texts=[("LICENSE", "BARFOO TEXT")])]
    _good_payload(tmp_path)
    inventory = tmp_path / "THIRD-PARTY-LICENSES.txt"
    rendered = render_licenses([*components, Component("python", "foo", "1.0", "MIT", texts=[])])
    inventory.write_text(rendered, encoding="utf-8")
    with pytest.raises(LicenseInventoryError, match=re.escape("'foo 1.0'")):
        verify_bundled_licenses(tmp_path)
    inventory.write_text(render_licenses(components), encoding="utf-8")
    verify_bundled_licenses(tmp_path)


def test_verify_accepts_a_known_textless_component_without_rendered_text(tmp_path: Path) -> None:
    """Control for the opposite overshoot: reviewed textless components must not fail the verify step."""
    components = [
        Component(eco, f"{eco}-pkg", "1.0", "MIT", texts=[("LICENSE", f"{eco} " + "x" * 30_000)]) for eco in ECOSYSTEMS
    ] + [Component("javascript", "mpg123-decoder", "1.0.3", "MIT", texts=[])]
    _good_payload(tmp_path)
    (tmp_path / "THIRD-PARTY-LICENSES.txt").write_text(render_licenses(components), encoding="utf-8")
    verify_bundled_licenses(tmp_path)
