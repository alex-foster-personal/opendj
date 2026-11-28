from __future__ import annotations

from pathlib import Path

from scripts.format_proof_git import _git
from scripts.format_proof_model import CFG, Result
from scripts.format_proof_shell import CFG as SHELL_CFG


def _identity_verdict(repo: Path, sha: str, shallow: bool) -> tuple[int, list[str]]:
    """(0, []) when a listed SHA is a commit in HEAD whose subject claims format-only, else (1 or 2, why)."""
    kind = _git(repo, "cat-file", "-t", sha, check=False)
    if kind.returncode != 0 and shallow:
        return 2, [f"[ignore-revs] UNKNOWN {sha} not visible in this shallow clone"]
    if kind.returncode != 0:
        return 1, [f"[ignore-revs] FAIL {sha} is not a commit in this repository"]
    if kind.stdout.strip() != "commit":
        # Not `<sha>^{commit}`: that peels a tag, and blame skips only the commit's own SHA.
        return 1, [f"[ignore-revs] FAIL {sha} is a {kind.stdout.strip()} object, not a commit"]
    if _git(repo, "merge-base", "--is-ancestor", sha, "HEAD", check=False).returncode != 0:
        return 1, [f"[ignore-revs] FAIL {sha} is not an ancestor of HEAD (squash or rebase merge?)"]
    subject = _git(repo, "log", "-1", "--format=%s", sha).stdout.strip()
    if not subject.startswith(CFG.FORMAT_SUBJECT_PREFIX):
        return 1, [f"[ignore-revs] FAIL {sha} subject is not {CFG.FORMAT_SUBJECT_PREFIX}: {subject!r}"]
    return 0, []


def _proof_verdict(repo: Path, sha: str, shallow: bool, install_shfmt: bool) -> tuple[int, list[str]]:
    """(0, SKIP lines) when a listed commit has one parent and `prove` passes against it: the subject is a claim."""
    parents = _git(repo, "rev-list", "--parents", "-n", "1", sha).stdout.split()[1:]
    if not parents and shallow:
        return 2, [f"[ignore-revs] UNKNOWN {sha}: this shallow clone cuts off its parent"]
    if len(parents) != 1:
        return 1, [f"[ignore-revs] FAIL {sha} has {len(parents)} parents, so no single diff proves it"]
    from scripts import format_proof

    proof = format_proof.prove(repo, parents[0], sha, install_shfmt=install_shfmt)
    if proof.exit_code == 1:
        return 1, [f"[ignore-revs] FAIL {sha} is not format-only against its parent:", *proof.lines]
    if proof.exit_code == 2:
        return 2, [f"[ignore-revs] UNKNOWN {sha} cannot be proven format-only against its parent:", *proof.lines]
    skipped = [line for line in proof.lines if line.startswith(SHELL_CFG.SKIP_PREFIX)]
    return 0, ([f"[ignore-revs] SKIP {sha}: its shell scripts were NOT re-proven:", *skipped] if skipped else [])


def _parse_ignore_revs_text(text: str) -> tuple[list[str], Result | None]:
    shas: list[str] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not CFG.SHA_RE.match(line):
            return [], Result(1, lines=[f"[ignore-revs] FAIL line {number}: not a full 40-hex SHA: {line!r}"])
        shas.append(line)
    return shas, None


def _ignore_revs_shas_at_rev(repo: Path, rev: str, rel_path: str) -> tuple[list[str] | None, Result | None]:
    shallow = _git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    if _git(repo, "cat-file", "-e", f"{rev}^{{commit}}", check=False).returncode != 0:
        if shallow:
            return None, Result(2, lines=[f"[ignore-revs] UNKNOWN base {rev} not visible in this shallow clone"])
        return None, Result(1, lines=[f"[ignore-revs] FAIL base {rev} is not a commit in this repository"])
    show = _git(repo, "show", f"{rev}:{rel_path}", check=False)
    if show.returncode != 0:
        return [], None
    shas, err = _parse_ignore_revs_text(show.stdout)
    if err:
        return None, err
    return shas, None


def _shas_to_prove(repo: Path, shas: list[str], base: str, base_shas: list[str]) -> set[str]:
    """The SHAs base does not list, plus listed commits whose files the branch changed since its fork."""
    listed_at_base = set(base_shas)
    to_prove = {sha for sha in shas if sha not in listed_at_base}
    fork = _git(repo, "merge-base", base, "HEAD", check=False).stdout.strip()
    branch_files = set(_git(repo, "diff", "--name-only", fork, "HEAD").stdout.split("\n")) if fork else set()
    for sha in shas:
        if sha in to_prove or _git(repo, "cat-file", "-t", sha, check=False).returncode != 0:
            continue
        listed_files = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha).stdout.split("\n")
        if branch_files & {name for name in listed_files if name}:
            to_prove.add(sha)
    return to_prove


def _base_scope(repo: Path, shas: list[str], base: str, only_new: bool) -> set[str] | Result:
    """The SHAs to prove, or a FAIL/UNKNOWN: every SHA base lists must still be listed at HEAD."""
    base_shas, base_err = _ignore_revs_shas_at_rev(repo, base, CFG.IGNORE_REVS_FILE)
    if base_err:
        return base_err
    assert base_shas is not None
    missing = [sha for sha in base_shas if sha not in set(shas)]
    if missing:
        return Result(1, lines=[f"[ignore-revs] FAIL SHA {missing[0]} listed at base {base} is missing at HEAD"])
    return _shas_to_prove(repo, shas, base, base_shas) if only_new else set(shas)


def check_ignore_revs(
    repo: Path, path: Path, base: str | None = None, only_new: bool = False, install_shfmt: bool = False
) -> Result:
    """Identity-check every listed SHA and prove it format-only; with base and only_new, prove only the new ones."""
    shas, parse_err = _parse_ignore_revs_text(path.read_text())
    if parse_err:
        return parse_err
    to_prove: set[str] = set(shas)
    if base is not None:
        scoped = _base_scope(repo, shas, base, only_new)
        if isinstance(scoped, Result):
            return scoped
        to_prove = scoped
    shallow = _git(repo, "rev-parse", "--is-shallow-repository").stdout.strip() == "true"
    result = Result(0, files_checked=len(shas))
    unknown: list[str] = []
    skipped: list[str] = []
    for sha in shas:
        verdict, lines = _identity_verdict(repo, sha, shallow)
        if verdict == 0 and sha in to_prove:
            verdict, lines = _proof_verdict(repo, sha, shallow, install_shfmt)
        if verdict == 0:
            skipped.extend(lines)
        elif verdict == 1:
            result.exit_code = 1
            result.lines.extend(lines)
        elif verdict == 2:
            unknown.extend(lines)
    if result.exit_code == 0 and unknown:
        result.exit_code = 2
        result.lines.extend(unknown)
    if result.exit_code == 0:
        proven_on_base = len(shas) - len(to_prove)
        scope = f"; {len(to_prove)} proven now, {proven_on_base} proven on base" if proven_on_base else ""
        if skipped:
            scope += f"; SHELL PROOF SKIPPED for {sum(line.startswith('[ignore-revs] SKIP') for line in skipped)}"
        result.lines.extend(skipped)
        result.lines.append(
            f"[ignore-revs] OK {len(shas)} listed commit(s), each in HEAD and proven format-only{scope}"
        )
    return result
