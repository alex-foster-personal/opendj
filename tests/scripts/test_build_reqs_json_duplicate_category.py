"""Regression: duplicate v1 ``### ... (CODE)`` headings fail the reqs builder (issue #2748)."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import build_reqs_json as mod

SAMPLE_DUPLICATE_CATEGORY = """\
# Requirements: sample

## v1 Requirements

### Category Alpha (DUPCAT)

- [ ] **DUPCAT-01**: First requirement under the first header.

### Category Beta (DUPCAT)

- [ ] **DUPCAT-02**: Second requirement under a duplicate code header.

## v2 Requirements

## Out of Scope

| Feature | Reason |
|---------|--------|

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
"""


@pytest.fixture
def reqs_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Temporary REQUIREMENTS.md as ``build_reqs_json.SOURCE`` (no repo fragments)."""
    src = tmp_path / "REQ.md"
    monkeypatch.setattr(mod, "SOURCE", src)
    return src


SAMPLE_SINGLE_CATEGORY = """\
# Requirements: sample

## v1 Requirements

### Category Alpha (DUPCAT)

- [ ] **DUPCAT-01**: Only requirement under the sole header.

## v2 Requirements

## Out of Scope

| Feature | Reason |
|---------|--------|

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
"""


@pytest.mark.requirement("REQHYG-15432")
def test_duplicate_v1_category_code_exits_with_line_numbers(reqs_source: Path) -> None:
    """[if] two v1 headings share one category code with different names [then] ``_build_payload`` raises naming the code and both line numbers, [else stop]."""
    reqs_source.write_text(SAMPLE_DUPLICATE_CATEGORY, encoding="utf-8")

    with pytest.raises(ValueError, match=r"DUPCAT x2 \(lines 5, 9\)") as exc:
        mod._build_payload()

    assert "v1 category code(s) more than once under conflicting names" in str(exc.value)


@pytest.mark.requirement("REQHYG-15432")
def test_single_v1_category_code_still_builds(reqs_source: Path) -> None:
    """[if] each v1 category code appears once [then] ``_build_payload`` succeeds, [else stop]."""
    reqs_source.write_text(SAMPLE_SINGLE_CATEGORY, encoding="utf-8")

    payload = mod._build_payload()
    assert "DUPCAT" in payload["v1"]
    assert [r["id"] for r in payload["v1"]["DUPCAT"]["requirements"]] == ["DUPCAT-01"]
