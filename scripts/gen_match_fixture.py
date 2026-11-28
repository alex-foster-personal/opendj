"""Write the browser's match-score fixture from apps/shared/harmonic.py.

The Match column's 0-100 score must be the server's ``track_compatibility``. The browser port
(``apps/webui/frontend/src/lib/rb/match-score.ts``) is pinned to this fixture, which records the
Python score and its measured terms over a grid of key, BPM and rating pairs, missing values
included, the way ``gen_camelot_rules_ts`` pins the Camelot rules. ``--check`` exits 1 when the
committed fixture differs from what this script would write.

Usage: uv run --no-sync python -m scripts.gen_match_fixture [--check] [--fixture PATH]
"""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

from apps.shared.harmonic import track_compatibility, track_compatibility_terms

FIXTURE_PATH = Path(__file__).resolve().parents[1] / "apps/webui/frontend/tests/fixtures/match-score.json"

#: Camelot and musical keys both notations accept, one unparsable key and none.
KEYS = (None, "8A", "9A", "8B", "10A", "3B", "Am", "not a key")
BPMS = (None, 0.0, 128.0, 124.0, 64.0)
RATINGS = (None, 0, 3, 5)
REFERENCES = (
    {"key": "8A", "bpm": 128.0, "rating": 3},
    {"key": "F#m", "bpm": 120.0, "rating": 0},
    {"key": None, "bpm": None, "rating": None},
)


def fixture_cases() -> list[dict[str, object]]:
    cases: list[dict[str, object]] = []
    for reference in REFERENCES:
        for key, bpm, rating in itertools.product(KEYS, BPMS, RATINGS):
            row = {"key": key, "bpm": bpm, "rating": rating}
            args = (reference["key"], reference["bpm"], reference["rating"], key, bpm, rating)
            terms = track_compatibility_terms(*args)
            cases.append({"reference": reference, "row": row, "terms": terms, "score": track_compatibility(*args)})
    return cases


def render_fixture() -> str:
    lines = ",\n".join(f"\t\t{json.dumps(case, sort_keys=True)}" for case in fixture_cases())
    return f'{{\n\t"generator": "scripts/gen_match_fixture.py",\n\t"cases": [\n{lines}\n\t]\n}}\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="exit 1 when the committed fixture is stale")
    parser.add_argument("--fixture", type=Path, default=FIXTURE_PATH)
    args = parser.parse_args(argv)
    text = render_fixture()
    if args.check:
        current = args.fixture.read_text(encoding="utf-8") if args.fixture.exists() else None
        if current != text:
            print(f"[ERROR] {args.fixture} is stale; run: uv run --no-sync python -m scripts.gen_match_fixture")
            return 1
        print(f"[OK] {args.fixture} matches apps/shared/harmonic.py")
        return 0
    args.fixture.parent.mkdir(parents=True, exist_ok=True)
    args.fixture.write_text(text, encoding="utf-8")
    print(f"wrote {args.fixture}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
