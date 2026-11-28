"""Ancestry warning for scripts/hotfix_installed_app.py (pure, git is injected).

When the installed base is not an ancestor of HEAD, a hot fix silently takes out every commit
the app carries that HEAD does not (two threads hot fixing one app from two lines of a release
branch, #15202). This module names those commits so the run can print one loud warning and carry
on: a deliberate revert stays one command with no new gate.

Requirements (mini-PRD):
- ✔︎ ✅ 🎯 [if] base is not an ancestor of head and ``head..base`` holds two commits [then]
  :func:`removed_commits` returns both ``--oneline`` entries and :func:`ancestry_warning` builds one
  ``[WARN]`` line followed by them [else stop].
- ✔︎ ✅ 🎯 [if] base is an ancestor of head [then] :func:`removed_commits` returns ``[]`` and no
  warning is built [else stop].
- ✔︎ ✅ 🎯 [if] git answers the ancestry question with anything but yes or no [then]
  :class:`AncestryError` is raised, never a guess [else stop].

-Claude
"""

from __future__ import annotations

from collections.abc import Callable

GitRun = Callable[..., tuple[int, str]]  # git(*args) -> (returncode, stdout); never raises on nonzero


class AncestryError(RuntimeError):
    """git answered the ancestry question with something other than yes or no."""


def removed_commits(base: str, head: str, git: GitRun) -> list[str]:
    """``git log --oneline head..base`` lines when base is not an ancestor of head, else ``[]``."""
    code, _ = git("merge-base", "--is-ancestor", base, head)
    if code == 0:
        return []
    if code != 1:
        raise AncestryError(f"git merge-base --is-ancestor {base} {head} failed (exit {code})")
    code, out = git("log", "--oneline", f"{head}..{base}")
    if code != 0:
        raise AncestryError(f"git log --oneline {head}..{base} failed (exit {code})")
    return [line for line in out.splitlines() if line.strip()]


def ancestry_warning(lines: list[str]) -> str:
    """One ``[WARN]`` line saying the base is not an ancestor, then each removed commit indented."""
    if not lines:
        raise ValueError("ancestry_warning needs at least one removed commit")
    header = (
        f"[WARN] the installed base is not an ancestor of HEAD; "
        f"this hot fix removes {len(lines)} commit(s) the app carries:"
    )
    return "\n".join([header, *(f"  {line}" for line in lines)])
