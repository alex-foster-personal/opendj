"""Kept markdown that names a withheld path: the shared check, standard library only.

The public mirror keeps root `*.md` and `docs/**` markdown (not `docs/threads/`), and
withholds `specs/`, `app_docs/`, `docs/threads/`, `handoffs/` and most of `.planning/`.
A kept file that names a withheld path is a dead link in the mirror. A PR that changes only
kept markdown comes out of ci.yml's scope, so pytest never runs
`tests/scripts/test_oss_private_refs_kept_markdown.py` (#15436). `scripts/ci_tree_hygiene.py`
runs on every pull request with the runner's own `python3`, so the check lives here once and
both call it.

[if] a tracked kept markdown file names a withheld path [then] `kept_markdown_findings` returns
its path, line and reference, [else stop].
"""

from __future__ import annotations

from pathlib import Path

from scripts.oss_private_refs import private_refs, tracked_files

WITHHELD_PREFIX = ("specs/", "app_docs/", "docs/threads/", "handoffs/")
WITHHELD_PLANNING = (
    ".planning/MAINTAINER-QUEUE.md",
    ".planning/MERGE-QUEUE.md",
    ".planning/roformer-spike-plan.md",
    ".planning/bifrost2-handoff",
    ".planning/cloudsync-levels-map-2026-09-11.md",
    ".planning/b2b-shared-booth/",
    ".planning/todos/",
    ".planning/strategy-brain/",
    ".planning/seeds/",
    "private-path-redacted/",
)


def publish_tracked(tracked: frozenset[str]) -> frozenset[str]:
    out: set[str] = set()
    for path in tracked:
        if path.startswith(WITHHELD_PREFIX):
            continue
        if any(path == item.rstrip("/") or path.startswith(item) for item in WITHHELD_PLANNING):
            continue
        out.add(path)
    return frozenset(out)


def is_kept_markdown(rel: str) -> bool:
    if not rel.endswith(".md"):
        return False
    if rel.startswith("docs/threads/"):
        return False
    if rel == "FILETREE.md":
        # Private-checkout inventory: test_filetree.py requires naming withheld trees here.
        return False
    return rel.startswith("docs/") or "/" not in rel


def kept_markdown_findings(root: Path) -> list[tuple[str, int, str]]:
    """(path, line, reference) for each withheld path a tracked kept markdown file names."""
    tracked = publish_tracked(tracked_files(root))
    found: list[tuple[str, int, str]] = []
    for rel in sorted(tracked):
        if not is_kept_markdown(rel):
            continue
        path = root / rel
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b"\0" in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        found.extend((rel, text.count("\n", 0, m.start()) + 1, m.group()) for m in private_refs(text, tracked))
    return found
