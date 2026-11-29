"""The ``setup.starter-pack`` job worker subprocess (ONBOARD-17120).

Same stdout contract as :mod:`apps.engine_core.setup.worker`: one
``{"progress", "message"}`` JSON object per line and nothing else, so every
other print goes to stderr. ``MDT_DATA_DIR`` is set before the first
``apps.shared`` import because those modules bind their paths at import time.

-Claude
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m apps.onboarding.starter_pack.worker")
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--manifest-url", required=True)
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir)
    if not data_dir.is_absolute():
        print(f"[ERROR] --data-dir must be absolute, got {args.data_dir!r}", file=sys.stderr)
        return 1
    os.environ["MDT_DATA_DIR"] = str(data_dir)
    from apps.onboarding.starter_pack.install import install_starter_pack
    from apps.onboarding.starter_pack.manifest import StarterPackError

    stream = sys.stdout

    def emit(progress: float, message: str) -> None:
        stream.write(json.dumps({"progress": round(float(progress), 4), "message": message}) + "\n")
        stream.flush()

    with contextlib.redirect_stdout(sys.stderr):
        try:
            outcome = install_starter_pack(data_dir=data_dir, manifest_url=args.manifest_url, emit=emit)
        except StarterPackError as exc:
            print(f"[ERROR] {exc.code}: {exc}", file=sys.stderr)
            return 1
    emit(1.0, f"{outcome.status}: {outcome.tracks} tracks in playlist {outcome.playlist_name!r}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
