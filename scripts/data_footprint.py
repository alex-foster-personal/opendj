"""Print Open DJ's read-only disk footprint report as a table or JSON (issue #15212).

    python -m scripts.data_footprint [--data-root DIR] [--json]

Reads only; see :mod:`apps.shared.data_footprint`.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from apps.shared.data_footprint import footprint_dicts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-root", type=Path, default=None, help="data root (default: the engine data dir)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = parser.parse_args(argv)
    rows = footprint_dicts(args.data_root)
    if args.json:
        json.dump(rows, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0
    for row in rows:
        size = f"{row['bytes']:>15,}" if row["present"] else f"{'absent':>15}"
        regen = "regenerable" if row["regenerable"] else "keep"
        print(f"{row['name']:<18} {size}  {regen:<11}  {row['writer']}  ({row['path']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
