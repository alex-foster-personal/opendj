"""REQHYG-03 audit over the prompt_ask verdicts already stored on the provenance ledger.

The sweep stores one `prompt_ask` verdict per ledger row (#14807): either
`{behaviour_bearing, reason, source}` or `{unavailable}`. This audit trusts that
stored verdict and never re-classifies, so a row the closed-verb regex cannot
read ("Improve the waveform renderer") is still audited when the stored verdict
says it is behaviour-bearing.

A row with no verdict, or a stored UNAVAILABLE, makes the whole run UNAVAILABLE
(exit 3), never a clean 0: a broken classifier must not pass as "nothing to audit".

Stdlib only; it does not import `scripts.prompt_asks` or pydantic.

    python -m scripts.prompt_asks_audit --ledger <path to prompts.jsonl>
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROMPT_ASK_FIELD = "prompt_ask"
EXIT_UNAVAILABLE = 3


@dataclass(frozen=True)
class AuditResult:
    """Rows whose stored verdict is behaviour-bearing, and how many rows had no usable verdict."""

    audited: tuple[Mapping[str, Any], ...]
    unavailable: int
    total: int


def _stored_behaviour(row: Mapping[str, Any]) -> bool | None:
    """The stored behaviour_bearing bool, or None when the row has no usable verdict."""
    verdict = row.get(PROMPT_ASK_FIELD)
    if not isinstance(verdict, Mapping) or verdict.get("unavailable") is not None:
        return None
    behaviour = verdict.get("behaviour_bearing")
    return behaviour if isinstance(behaviour, bool) else None


def audit(rows: Iterable[Mapping[str, Any]]) -> AuditResult:
    audited: list[Mapping[str, Any]] = []
    unavailable = 0
    total = 0
    for row in rows:
        total += 1
        behaviour = _stored_behaviour(row)
        if behaviour is None:
            unavailable += 1
        elif behaviour:
            audited.append(row)
    return AuditResult(audited=tuple(audited), unavailable=unavailable, total=total)


def read_ledger(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledger", type=Path, required=True, help="the provenance ledger (prompts.jsonl)")
    args = parser.parse_args(argv)
    result = audit(read_ledger(args.ledger))
    if result.unavailable:
        print(
            f"UNAVAILABLE: {result.unavailable} of {result.total} ledger row(s) have no stored prompt_ask verdict",
        )
        return EXIT_UNAVAILABLE
    print(f"AUDIT: {len(result.audited)} of {result.total} ledger row(s) are behaviour-bearing")
    for row in result.audited:
        print(f"  {row.get('at') or '-'} {row.get('tool') or '-'}: {row.get('text', '')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
