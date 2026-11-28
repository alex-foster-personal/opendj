"""Prove a formatting commit is format-only, and keep .git-blame-ignore-revs honest.

Issue #4456 lands a whole-tree formatter pass in parts, and blame is told to skip
each part's commit. That is only safe if the commit really changed nothing but
layout, and only works if the SHA blame is told about is the one main contains.

    python -m scripts.format_proof prove --base <rev> [--head <rev>]
    python -m scripts.format_proof ignore-revs [--file .git-blame-ignore-revs] [--base REV [--new-only] [--all]]
        [--install-shfmt]

Requirements (mini-PRD):
  prove  ✔︎
    Every .py file the range modifies decodes by its own cookie (so a cookie moved in
    or out of reach is judged by what the bytes then MEAN), parses on both sides and
    has an equal AST, each docstring's value (as for any string) untouched or exactly ruff's re-layout of it:
    each line's trailing whitespace stripped, the first line's leading whitespace too,
    and the rest re-indented to the statement with their relative indent kept (Black's
    safety check strips every line, which would pass a change to a doctest's relative
    indentation; inspect.cleandoc expands every tab and drops blank first lines, which
    ruff keeps). Every comment (prose, `# type:`, noqa, nosec, pragma, fmt: ...)
    keeps its text, its order, how many AST nodes open and close before it, how many
    names, keywords, numbers and operators precede it, which piece of an implicitly
    concatenated string it follows, and whether code precedes it on its line.
    Only its line may change, and its text only to exactly what ruff makes of it:
    trailing whitespace stripped, one space added after `#`. Where ruff formats nothing, inside a `# fmt: off` or
    `# yapf: disable` region and on the other lines of a statement with a trailing `# fmt: skip`, a comment's text
    and a docstring stay exactly as they were. A region whose first statement is simple and skipped is no region:
    ruff holds that statement alone and formats on. A shebang stays on byte 0, or stays off it.
      [if] a changed file's value, name or structure differs [then ⛔️] exit 1 naming it
      [if] a docstring's relative indentation changes [then ⛔️] exit 1
      [if] a docstring's tab between words, form feed, blank first line or escaped whitespace changes [then ⛔️] exit 1
      [if] a docstring gains whitespace ruff would strip, or leaves its statement's indent [then ⛔️] exit 1
      [if] ruff re-lays a docstring with an escape, an indent not tabs then spaces, or a `"` by a quote [then ⛔️] exit 1
      [if] a comment is added, removed, reworded, reordered, or moved past a node or fixed token [then ⛔️] exit 1
      [if] a comment or docstring changes at all in a `# fmt: off` region or `# fmt: skip` statement [then ⛔️] exit 1
      [if] a region's later skip, a skipped compound header, or a trailing `# fmt: on` hides an edit [then ⛔️] exit 1
      [if] ruff ends a region sooner than the model (a dedented comment, `elif`, `match = ...`) [then ⛔️] exit 1 (safe)
      [if] ruff moves a trailing operator past an end-of-line comment [then ⛔️] exit 1 (no count tells it from a move)
      [if] an end-of-line comment moves onto its own line, e.g. a block header's pragma into the body [then ⛔️] exit 1
      [if] a shebang moves off byte 0 or onto it [then ⛔️] exit 1
      [if] the range adds, deletes or renames a file, or changes a file's mode [then ⛔️] exit 1
      [if] the range also modifies a file that is not .py [then ⛔️] exit 2 UNKNOWN, since no AST can prove it
        (a frontend source under apps/webui/frontend is proven by scripts/format_proof_prettier.py instead,
        and a shell script by scripts/format_proof_shell.py)
      [if] a changed .py path is a symlink or a submodule, not a regular file [then ⛔️] exit 2 UNKNOWN
      [if] a file does not decode or parse, or no .py file changed [then ⛔️] exit 2 UNKNOWN, never a pass
  ignore-revs  ✔︎
    Every listed SHA names a commit object itself, is an ancestor of HEAD, has a style(format): subject, and has
    one parent against which `prove` passes: the subject is a claim, the proof is what blame may rely on.
      [if] a listed commit changes code or a comment against its parent [then ⛔️] exit 1
      [if] a listed commit is a merge or a root commit [then ⛔️] exit 1
      [if] a listed commit also changes a file prove cannot read [then ⛔️] exit 2 UNKNOWN
      [if] a line is not a full 40-hex SHA or a comment [then ⛔️] exit 1
      [if] a SHA names a tag or other object that only peels to a commit [then ⛔️] exit 1
      [if] a SHA is not an ancestor of HEAD (squash or rebase merge) [then ⛔️] exit 1
      [if] the clone is shallow and cannot see a SHA or its parent [then ⛔️] exit 2 UNKNOWN
      [if] --base is set and a SHA listed at base is missing at HEAD [then ⛔️] exit 1
      [if] --base is set and every base SHA is kept while HEAD adds more [then ⛔️] exit 0
      [if] --base is set and the base file is missing or header-only [then ⛔️] exit 0
      [if] --base is set and the clone cannot read the base rev [then ⛔️] exit 2 UNKNOWN
    With --base and --new-only (pre-push step 3b) only the SHAs the base does not list, and listed
    commits whose files the branch changed since its merge-base with the base, are proven again; every
    SHA still gets the identity checks. A listed commit is immutable and was proven when it landed.
      [if] the branch adds no entry and touches no listed commit's files [then ⛔️] prove never runs
      [if] the branch adds a forged entry [then ⛔️] exit 1, since every new entry is proven
      [if] --new-only is not given, or --all is [then ⛔️] every listed SHA is proven again (CI)
    With --install-shfmt (pre-push step 3b, issue #4456 part 9) a missing or other-version shfmt is installed
    on demand, sha256-checked, before a shell commit is re-proven.
      [if] shfmt cannot be downloaded (offline) [then ⛔️] a loud SKIP line naming `just shfmt-install`, the
        shell proof not run and the OK line counting it as SKIPPED; never a silent pass
      [if] --install-shfmt is not given [then ⛔️] a missing shfmt stays exit 2 UNKNOWN (CI, `just fmt-proof`)

What could satisfy this without satisfying its intent: a normalizer that strips
whitespace from EVERY string would pass a real edit to a string value, so only
docstring positions are re-laid (tests/quality/test_format_proof_docstrings.py pins
that), and one that strips BOTH sides would pass whitespace ADDED to a docstring, so
each head docstring must be its base or ruff's exact output for it. Allowing ruff's
output everywhere would pass a hand edit inside `# fmt: off`, where ruff changes nothing,
so there a comment or docstring must match exactly (`scripts/format_proof_regions.py` reads where).
A proof over zero files would read as success, so it exits 2 instead. A style(format):
subject is only a claim, so ignore-revs proves every listed commit again. A comment's
LINE is not compared, because every re-wrap above it moves it; its place in the tree
is, counted in nodes and in the tokens ruff never adds or drops. So a noqa or type-ignore
moved to another statement or argument fails even when a count-based ratchet would net
to zero, and so does a whole-module type-ignore moved below the module's first line.
Whether a pragma still covers its finding after a re-wrap inside one statement is not
an AST property: the part's ruff and mypy ratchet runs decide that. Reading both sides
as utf-8 would pass a cookie moved out of reach, so each side decodes as Python would.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scripts.format_proof_git import _blob as _blob_impl


def _blob(repo: Path, rev: str, path: str) -> bytes:
    return _blob_impl(repo, rev, path)


from scripts.format_proof_ignore_revs import check_ignore_revs
from scripts.format_proof_model import (  # noqa: F401  # re-exported: the public surface callers import from scripts.format_proof
    CFG,
    Comment,
    Docstring,
    Place,
    Result,
    Side,
)
from scripts.format_proof_prove import prove

REPO = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_prove = sub.add_parser("prove", help="prove base..head changed Python layout only")
    p_prove.add_argument("--base", required=True)
    p_prove.add_argument("--head", default="HEAD")
    p_revs = sub.add_parser("ignore-revs", help="check every SHA in the blame ignore file")
    p_revs.add_argument("--file", type=Path, default=REPO / CFG.IGNORE_REVS_FILE)
    p_revs.add_argument("--base", default=None, help="rev whose listed SHAs must still appear at HEAD")
    p_revs.add_argument(
        "--new-only", action="store_true", help="with --base, prove only SHAs the base lacks or the branch touched"
    )
    p_revs.add_argument("--all", action="store_true", help="prove every listed SHA again; overrides --new-only")
    for sub_parser in (p_prove, p_revs):
        sub_parser.add_argument(
            "--install-shfmt", action="store_true", help="install the pinned shfmt on demand; SKIP loudly when offline"
        )
    args = parser.parse_args(argv)
    if args.command == "prove":
        result = prove(REPO, args.base, args.head, install_shfmt=args.install_shfmt)
    elif args.command == "ignore-revs":
        result = check_ignore_revs(
            REPO,
            args.file,
            base=args.base,
            only_new=args.base is not None and args.new_only and not args.all,
            install_shfmt=args.install_shfmt,
        )
    else:
        raise SystemExit(f"unhandled command {args.command}")
    print("\n".join(result.lines))
    return result.exit_code


if __name__ == "__main__":
    sys.exit(main())
