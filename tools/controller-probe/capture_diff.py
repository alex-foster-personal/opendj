from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from capture_map import is_accounted_for
from capture_model import (
    VERDICT_MATCH,
    VERDICT_MISMATCH,
    VERDICT_SKIPPED,
    DiffReport,
    DiffRow,
    ExpectedMap,
)


def compute_verdict(expected: Mapping[str, Any], observed: Sequence[Mapping[str, Any]], skipped: bool) -> str:
    """Grade one capture entry.

    An explicit skip, and a step that gathered NO messages at all, are both
    ``skipped``: absence of evidence is not evidence of a wrong wire. Only a
    step that saw traffic and never saw the expected pair is a ``mismatch``.
    """
    if skipped or not observed:
        return VERDICT_SKIPPED
    wanted = (expected["status"], expected["code"])
    for message in observed:
        if (message["status"], message["code"]) == wanted:
            return VERDICT_MATCH
    return VERDICT_MISMATCH


def _format_expected(expected: Mapping[str, Any]) -> str:
    return f"{expected['kind']} ch{expected['ch']} status 0x{expected['status']:02X} code {expected['code']}"


def _format_observed(observed: Sequence[Mapping[str, Any]]) -> str:
    if not observed:
        return "(nothing)"
    pairs: list[str] = []
    for message in observed:
        text = f"0x{message['status']:02X}/{message['code']}"
        if text not in pairs:
            pairs.append(text)
    return " ".join(pairs)


def build_diff_report(capture: Mapping[str, Any], expected_map: ExpectedMap) -> DiffReport:
    """Grade a whole capture file against the expected map.

    ``not_attempted`` counts expected-map controls with no entry in the capture
    at all. A filtered walk therefore reports a large not-attempted figure by
    construction; it is the count against the FULL map, not against the filter,
    because the capture file does not record which filter produced it.
    """
    rows: list[DiffRow] = []
    counts = {VERDICT_MATCH: 0, VERDICT_MISMATCH: 0, VERDICT_SKIPPED: 0}
    extras: list[tuple[int, int]] = []
    for entry in capture["entries"]:
        expected = entry["expected"]
        observed = entry["observed"]
        verdict = compute_verdict(expected, observed, entry["verdict"] == VERDICT_SKIPPED)
        counts[verdict] += 1
        rows.append(
            DiffRow(
                control_id=entry["id"],
                expected_text=_format_expected(expected),
                observed_text=_format_observed(observed),
                verdict=verdict,
            )
        )
        for message in observed:
            pair = (message["status"], message["code"])
            if not is_accounted_for(expected_map.index, *pair) and pair not in extras:
                extras.append(pair)
    attempted = {entry["id"] for entry in capture["entries"]}
    not_attempted = sum(1 for control in expected_map.controls if control.id not in attempted)
    return DiffReport(
        rows=tuple(rows),
        match=counts[VERDICT_MATCH],
        mismatch=counts[VERDICT_MISMATCH],
        skipped=counts[VERDICT_SKIPPED],
        not_attempted=not_attempted,
        extras=tuple(sorted(extras)),
    )
