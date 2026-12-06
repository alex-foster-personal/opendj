"""Check that a built SPA (or an installed app) shows the committed start menu montage (PERFMODE-16004).

Usage::

    python -m scripts.check_start_menu_montage --app "/Applications/Open DJ.app"
    python -m scripts.check_start_menu_montage --build apps/webui/frontend/build

The montage is committed in ``apps/webui/frontend/static/start-menu-montage/`` (recorded on Creative
Commons music, credits in CREDITS.md beside it), with its SHA-256 sums in ``SHA256SUMS``. Every build
copies it, so this check answers three questions:

1. does the built start menu still reference ``/start-menu-montage/montage.{mp4,webm}``?
2. does every referenced path resolve to a non-empty file inside the same build?
3. is each file byte-for-byte the committed one? An older montage recorded on the owner's own
   library (commercial artwork, lyric lines, playlist names) must never ship again, and a build or
   hot fix that picked one up from a local folder fails here.

``--require-asset`` is kept for old callers and changes nothing: the files are always required.
Exit 0 = pass, 1 = fail. Read only.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

SPA_BUILD_IN_PAYLOAD = Path("Contents/Resources/payload/app/apps/webui/frontend/build")
MONTAGE_REF = re.compile(rb"/start-menu-montage/montage\.(?:mp4|webm)")
PINS_FILE = Path(__file__).resolve().parents[1] / "apps/webui/frontend/static/start-menu-montage/SHA256SUMS"


@dataclass(frozen=True)
class Result:
    ok: bool
    lines: tuple[str, ...]


def referenced_paths(build: Path) -> set[str]:
    """Montage paths the built JavaScript references."""
    found: set[str] = set()
    for chunk in (build / "_app").rglob("*.js"):
        found.update(match.decode() for match in MONTAGE_REF.findall(chunk.read_bytes()))
    return found


def read_pins(path: Path = PINS_FILE) -> dict[str, str]:
    """``sha256  name`` lines (sha256sum format) -> {name: sha256}. A missing file is an error."""
    pins: dict[str, str] = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        digest, name = line.split(maxsplit=1)
        pins[name.strip().lstrip("*")] = digest.lower()
    if not pins:
        raise SystemExit(f"[ERROR] {path} lists no files")
    return pins


def check_build(build: Path, require_asset: bool = True, pins: dict[str, str] | None = None) -> Result:
    """``require_asset=False`` lets a build with no montage at all pass as a skip (hot fix staging only).

    ``pins`` maps a file name to its expected SHA-256; a referenced file that differs fails.
    """
    if not (build / "index.html").is_file():
        return Result(False, (f"[FAIL] {build} is not a built SPA (no index.html)",))
    refs = referenced_paths(build)
    if not refs:
        return Result(False, (f"[FAIL] no chunk under {build / '_app'} references /start-menu-montage/",))
    lines: list[str] = [f"[OK] the start menu references {', '.join(sorted(refs))}"]
    missing = [ref for ref in sorted(refs) if not _non_empty(build / ref.lstrip("/"))]
    if missing and len(missing) == len(refs) and not require_asset:
        lines.append("[SKIP] this build has no montage files")
        return Result(True, tuple(lines))
    lines.extend(f"[FAIL] {ref} does not resolve to a non-empty file in {build}" for ref in missing)
    stale: list[str] = []
    for ref in sorted(set(refs) - set(missing)):
        name = ref.rsplit("/", 1)[1]
        if pins is None:
            continue
        want = pins.get(name)
        got = hashlib.sha256((build / ref.lstrip("/")).read_bytes()).hexdigest()
        if want != got:
            stale.append(
                f"[FAIL] {ref} is not the committed montage (sha256 {got[:12]}, expected {(want or 'no pin')[:12]})"
            )
    lines.extend(stale)
    if missing or stale:
        return Result(False, tuple(lines))
    lines.append(
        f"[OK] every referenced montage file is in {build}" + (" and matches SHA256SUMS" if pins is not None else "")
    )
    return Result(True, tuple(lines))


def _non_empty(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--app", type=Path, help="an installed Open DJ.app")
    target.add_argument("--build", type=Path, help="a built SPA directory")
    parser.add_argument(
        "--require-asset", action="store_true", help="kept for old callers; the files are always required"
    )
    parser.add_argument("--pins", type=Path, default=PINS_FILE, help="SHA256SUMS to compare against")
    args = parser.parse_args(argv)
    build = args.app / SPA_BUILD_IN_PAYLOAD if args.app is not None else args.build
    result = check_build(build, require_asset=True, pins=read_pins(args.pins))
    for line in result.lines:
        print(line)
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
