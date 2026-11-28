"""The pressure band honours the locked churn early warning, not only the kernel level."""

from __future__ import annotations

from typing import Any

import pytest

from apps.shared.machine_pressure import PRESSURE_CHURN_WEIGHT_SWAP, MachinePressureCache
from apps.shared.machine_pressure_signal import PRESSURE_CHURN_EARLY_WARNING

_PRIOR_VM_STAT = {"swapins": 0, "swapouts": 0, "decompressions": 0, "page_size": 16384}
# Past the elevated 5 s TTL, so the second read takes a fresh sample.
_SECOND_READ_AT = 10.0


def _sampler(kernel: int) -> Any:
    def sampler() -> dict[str, Any]:
        return {"load_average_1m": 1.0, "kernel_memory_pressure_level": kernel}

    return sampler


def _vm_stat_for_churn(churn_score: float) -> dict[str, int]:
    swap_per_s = int(churn_score // PRESSURE_CHURN_WEIGHT_SWAP)
    decomp_per_s = int(churn_score - swap_per_s * PRESSURE_CHURN_WEIGHT_SWAP)
    return {
        "swapins": int(swap_per_s * _SECOND_READ_AT),
        "swapouts": 0,
        "decompressions": int(decomp_per_s * _SECOND_READ_AT),
        "page_size": 16384,
    }


def _second_read(kernel: int, churn_score: float) -> dict[str, Any]:
    cache = MachinePressureCache()
    reads = [dict(_PRIOR_VM_STAT), _vm_stat_for_churn(churn_score)]
    cache.read(now=0.0, sampler=_sampler(kernel), vm_stat_reader=lambda: reads.pop(0))
    body = cache.read(now=_SECOND_READ_AT, sampler=_sampler(kernel), vm_stat_reader=lambda: reads.pop(0))
    assert body["churn_score"] == pytest.approx(churn_score)
    return body


@pytest.mark.requirement("PERFMODE-15440")
@pytest.mark.parametrize("churn", [PRESSURE_CHURN_EARLY_WARNING, 2 * PRESSURE_CHURN_EARLY_WARNING])
def test_fine_kernel_with_churn_at_the_early_warning_reads_warning(churn: int) -> None:
    """[if] the kernel level is 1 and churn_score is 500 or more [then] band is warning and band_reason is churn, [else stop]."""
    body = _second_read(1, churn)

    assert body["band"] == "warning"
    assert body["band_reason"] == "churn"


@pytest.mark.requirement("PERFMODE-15440")
def test_fine_kernel_below_the_early_warning_or_first_sample_stays_fine() -> None:
    """[if] the kernel level is 1 and churn is below 500 or not yet known [then] band is fine and band_reason is kernel, [else stop]."""
    below = _second_read(1, PRESSURE_CHURN_EARLY_WARNING - 1)
    assert below["band"] == "fine"
    assert below["band_reason"] == "kernel"

    cache = MachinePressureCache()
    first = cache.read(now=0.0, sampler=_sampler(1), vm_stat_reader=lambda: dict(_PRIOR_VM_STAT))
    assert "churn_score" not in first
    assert first["band"] == "fine"
    assert first["band_reason"] == "kernel"


@pytest.mark.requirement("PERFMODE-15440")
@pytest.mark.parametrize(("kernel", "band"), [(2, "warning"), (4, "critical")])
@pytest.mark.parametrize("churn", [0, PRESSURE_CHURN_EARLY_WARNING, 2 * PRESSURE_CHURN_EARLY_WARNING])
def test_elevated_kernel_keeps_its_own_band_whatever_the_churn(kernel: int, band: str, churn: int) -> None:
    """[if] the kernel level is 2 or 4 [then] band comes from the kernel whatever the churn, [else stop]."""
    body = _second_read(kernel, churn)

    assert body["band"] == band
    assert body["band_reason"] == "kernel"
