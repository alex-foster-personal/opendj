"""``opendj variants report`` reads variant_picks_export from the UI mirror (issue #15403)."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.opendj_cli.client import MalformedResult
from apps.opendj_cli.variants_report import dwell_report_rows, dwell_report_table

_TEST_ID = "variant_test_echo"


def _variants_registry() -> dict:
    return {
        _TEST_ID: {
            "value": "b",
            "default": "b",
            "options": ["a", "b", "c"],
            "active": True,
            "engine": "page",
        },
        "variant_fx_pitch_window": {
            "value": "narrow",
            "default": "narrow",
            "options": ["narrow", "wide"],
            "active": True,
            "engine": "webaudio",
        },
    }


def test_dwell_report_rows_empty_picks_lists_defaults_at_zero() -> None:
    """[if] picks are empty [then] every registered variant defaults with dwell 0, [else stop]."""
    variants = _variants_registry()
    export = {"rater": "maintainer", "exported_at": "2020-01-01T00:00:00.000Z", "picks": [], "dwell_s": {}}
    rows = dwell_report_rows(variants, export)
    assert rows == [
        ("variant_fx_pitch_window", "narrow", "0"),
        (_TEST_ID, "b", "0"),
    ]


def test_dwell_report_rows_flattens_export_dwell_s() -> None:
    """[if] export has dwell_s [then] rows match flattened id/value seconds, [else stop]."""
    variants = _variants_registry()
    export = {
        "rater": "maintainer",
        "exported_at": "2020-01-01T00:00:05.000Z",
        "picks": [
            {
                "id": _TEST_ID,
                "from": "b",
                "to": "c",
                "at": "1970-01-01T00:00:01.000Z",
                "any_deck_playing": True,
            }
        ],
        "dwell_s": {_TEST_ID: {"b": 1, "c": 3}},
    }
    rows = dwell_report_rows(variants, export)
    assert rows == [(_TEST_ID, "b", "1"), (_TEST_ID, "c", "3")]


def test_dwell_report_table_matches_golden_fixture_numbers() -> None:
    """[if] mirror matches #15402 computeDwellS golden case [then] dwell_s numbers match export, [else stop]."""
    variants = {_TEST_ID: {"value": "b", "default": "b", "options": ["b", "c"], "active": True}}
    export = {
        "rater": "maintainer",
        "exported_at": "1970-01-01T00:00:05.000Z",
        "picks": [
            {
                "id": _TEST_ID,
                "from": "b",
                "to": "c",
                "at": "1970-01-01T00:00:01.000Z",
                "any_deck_playing": True,
            }
        ],
        "dwell_s": {_TEST_ID: {"b": 1, "c": 3}},
    }
    rows = dwell_report_rows(variants, export)
    table = dwell_report_table(rows).splitlines()
    assert table[0].split() == ["id", "value", "dwell_s"]
    assert table[1].split() == [_TEST_ID, "b", "1"]
    assert table[2].split() == [_TEST_ID, "c", "3"]


def test_dwell_report_rows_refuses_missing_dwell_s_when_picks_exist() -> None:
    """[if] picks exist but dwell_s is absent [then] refuse with MalformedResult, [else stop]."""
    with pytest.raises(MalformedResult, match="dwell_s"):
        dwell_report_rows(_variants_registry(), {"picks": [{"id": "x"}], "dwell_s": None})


def test_dwell_report_rows_refuses_missing_picks() -> None:
    """[if] export has no picks array [then] refuse, [else stop]."""
    with pytest.raises(MalformedResult, match="picks"):
        dwell_report_rows(_variants_registry(), {"dwell_s": {}})


def test_variants_report_refuses_missing_variant_picks_export_on_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] variant_picks_export is missing [then] report refuses naming the key, [else stop]."""
    from apps.opendj_cli import variants_report

    class FakeClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        def mirror(self) -> dict[str, object]:
            return {"variants": _variants_registry()}

    monkeypatch.setattr(variants_report, "resolve_verified_origin", lambda lock: object())
    monkeypatch.setattr(variants_report, "EngineClient", FakeClient)
    with pytest.raises(MalformedResult, match="variant_picks_export"):
        variants_report.run([], as_json=False, lock=tmp_path / ".engine.lock")
