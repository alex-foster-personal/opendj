"""Pin the one shared byte-count parser in ``apps.shared.byte_count`` (issue #13151)."""

from __future__ import annotations

import pytest

from apps.shared import byte_count


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("512", 512),
        ("1K", 1024),
        ("1.5M", int(1.5 * 1024 * 1024)),
        ("2g", 2 * 1024**3),
        ("1T", 1024**4),
        ("1P", 1024**5),
        ("  4K\n", 4096),
    ],
)
def test_valid_byte_count_is_parsed(raw: str, expected: int) -> None:
    assert byte_count.parse_byte_count(raw) == expected


@pytest.mark.parametrize("raw", ["1X", "12KB", "", "M", "abc"])
def test_unsupported_unit_is_rejected(raw: str) -> None:
    assert byte_count.parse_byte_count(raw) is None


def test_existing_callers_share_the_one_parser() -> None:
    from apps.diagnostics import probe_native_metrics, probe_types
    from apps.shared import machine_metrics

    assert probe_types.parse_byte_count is byte_count.parse_byte_count
    assert probe_native_metrics.parse_byte_count is byte_count.parse_byte_count
    assert machine_metrics.parse_byte_count is byte_count.parse_byte_count
