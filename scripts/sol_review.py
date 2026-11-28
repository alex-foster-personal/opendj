"""Sol review lane: run GPT-5.6 over a PR diff and post the findings as
review threads, when the Codex GitHub app cannot.

WHY THIS EXISTS. `chatgpt-codex-connector[bot]` is the only reviewer
`review_coverage.EXPECTED_REVIEWERS` names, and at about 18:30Z on
Thu 4 Sep 2026 it ran out of quota and started posting a usage-limit notice
in place of every review (issue #1211). The coverage gate did its job and
reported MISS on every PR from that moment; PRs merged un-reviewed anyway.
The gate was never the problem. The missing piece was a SECOND ROUTE to the
same review, one whose quota is a different bucket.

Sol is that route: the same class of model reached through the Codex CLI on a
ChatGPT subscription seat instead of through the GitHub app. It bills the
subscription, never the OpenAI API -- every invocation strips
`OPENAI_API_KEY` from the child environment (see `_codex_argv`), for the
reason set out in the af-delegate-to-codex-subscription-not-api skill: the
precedence between an exported API key and `~/.codex/auth.json` is not
authoritatively documented, so it is guarded rather than trusted.

WHAT MAKES THIS A REVIEW AND NOT A COMMENT-SPRAYER:

  Pinned head. The SHA is taken from `git ls-remote`, not from the PR object,
  because `gh pr view`'s `headRefOid` lags the branch ref and a review posted
  against a stale head certifies a push nobody looked at. The two must AGREE
  before anything is posted (`_pinned_head`), so an in-flight push aborts the
  run rather than producing a review of the wrong tree.

  Idempotent per head. A Sol review already present for this exact SHA means
  the work is done; re-running posts nothing. Re-review after a push is a new
  SHA and therefore a new run, which is the same per-push cadence Codex has.

  Severity drives the verdict, mechanically. The model chooses P0-P3; this
  module derives BLOCKING/NON-BLOCKING from it, per AGENTS.md's review output
  convention (P0/P1 blocking, P2/P3 not). Letting the model emit both halves
  independently means the day it emits "P1 NON-BLOCKING" the merge gate tiers
  a blocker as debt-loggable.

  Findings survive a bad anchor. A finding whose line is not in the diff
  cannot be posted inline, so it is carried in the summary review instead of
  being dropped. Silently losing a P0 because of an off-by-one line number is
  the worst outcome available here.

Requirements (mini-PRD):
  / Post one review thread per finding, verdict and P-level leading the body.
    [if a finding posts without a P-level or verdict then broken]
  / Derive the verdict from the severity, never from the model's own wording.
    [if a P1 can post as NON-BLOCKING then broken]
  / Refuse to post against a head that `git ls-remote` and the PR disagree on.
    [if a review posts while the branch is mid-push then broken]
  / Skip a head that already carries a Sol review, unless forced.
    [if re-running doubles the threads then broken]
  / Never let a finding with an unpostable anchor vanish.
    [if a finding with a bad line number is dropped silently then broken]
  / Never bill the OpenAI API.
    [if OPENAI_API_KEY reaches the codex child environment then broken]
  / Run at the pinned CFG.MODEL and CFG.EFFORT, and refuse a run whose codex
    header names anything else; never inherit the seat default (REVIEW-21).
    [if the codex argv lacks -m CFG.MODEL or the effort override then broken]
    [if a header naming another model or effort is accepted then broken]
  / Log input, cached and output tokens separately, or UNKNOWN with a reason.
    [if the log line can read "tokens=1,068" for a 38k-token input then broken]
  / Under --seat auto, skip a remote seat that ssh cannot reach (exit 255)
    and try the next seat; raise only when every seat is spent or unreachable.
    [if auto fails over a reachable seat's non-255 error then broken]
    [if an explicit --seat 255 is skipped then broken]

Usage:
    python -m scripts.sol_review <PR> [--seat auto|local|<ssh-host>]
                                      [--dry-run] [--force]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

try:
    from scripts.review_gh import TriageError, _paginated_json_list
except ModuleNotFoundError as exc:
    if exc.name == "scripts":
        raise SystemExit("uv run --no-sync python -m scripts.sol_review") from None
    raise
from scripts.codex_home import CANDIDATE_HOMES, CodexHomeUnavailable, select_codex_home
from scripts.review_control_plane_carry import SUBMITTED_REVIEW_STATES
from scripts.review_lane import (
    BADGE_COLORS,
    CARRIED_FINDINGS_HEADER,
    REPO,
    Finding,
    anchorable_lines,
    carried_finding_lines,
    first_group,
    parse_findings,
    post_review,
    pr_title_and_body,
    review_head,
    reviewable_diff,
    split_by_anchor,
    unreviewed_note,
)
from scripts.review_prompt import ReviewPromptConfig, SOL_FENCE, build_prompt
from scripts.review_sol import is_sol_artifact, marker


#: ssh alias of the second subscription seat tried under `--seat auto` (#5639).
REMOTE_SEAT_ENV = "MDT_SOL_REMOTE_SEAT"
#: Comma-separated hostnames on which that seat runs directly instead of over ssh.
REMOTE_SEAT_HOSTNAMES_ENV = "MDT_SOL_REMOTE_SEAT_HOSTNAMES"
#: Required process env (#5639 stage 2); no alias default.
#: One ssh alias or hostname: no option-looking leading dash, no shell syntax.
_HOST_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]*")


def _host_name(variable: str, value: str) -> str:
    if not _HOST_NAME_RE.fullmatch(value):
        raise TriageError(f"{variable}: {value!r} is not an ssh host alias or hostname")
    return value


def remote_seat(environ: Mapping[str, str] | None = None) -> str:
    """The remote seat's ssh alias from MDT_SOL_REMOTE_SEAT."""
    env = os.environ if environ is None else environ
    value = (env.get(REMOTE_SEAT_ENV) or "").strip()
    if not value:
        raise TriageError(
            f"{REMOTE_SEAT_ENV} is not set; set it in the process environment (see .env.sample)"
        )
    return _host_name(REMOTE_SEAT_ENV, value)


def remote_seat_hostnames(environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """Hostnames where the remote seat is this machine."""
    env = os.environ if environ is None else environ
    raw = (env.get(REMOTE_SEAT_HOSTNAMES_ENV) or "").strip()
    if not raw:
        raise TriageError(
            f"{REMOTE_SEAT_HOSTNAMES_ENV} is not set; set it in the process environment (see .env.sample)"
        )
    names = {
        _host_name(REMOTE_SEAT_HOSTNAMES_ENV, n.strip())
        for n in raw.split(",")
        if n.strip()
    }
    if not names:
        raise TriageError(
            f"{REMOTE_SEAT_HOSTNAMES_ENV} is not set; set it in the process environment (see .env.sample)"
        )
    return frozenset(names)


def configured_seats(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Seat order for `--seat auto`; reads env on each call."""
    return ("local", remote_seat(environ))


def local_seat_hosts(environ: Mapping[str, str] | None = None) -> dict[str, frozenset[str]]:
    """Hostnames where a named remote seat runs directly; reads env on each call."""
    seat = remote_seat(environ)
    return {seat: remote_seat_hostnames(environ)}


class CFG:
    """Everything a reader needs to see to predict what a run will do."""

    #: Seats tried in order under `--seat auto`. "local" is this machine's
    #: `~/.codex`; anything else is an ssh host whose own `~/.codex` is a
    #: SEPARATE subscription seat with a separate quota window. Both are
    #: subscription seats: failing over between them never reaches the API.
    #: The model and reasoning effort every review runs at, passed explicitly so
    #: neither the seat's config.toml nor codex's own default decides how
    #: hard a review looks (REVIEW-21). Measured Thu 8 Oct 2026: with neither
    #: pinned, PR #5968 was reviewed by the seat default gpt-5.6-luna at medium
    #: in 15 s with 516 reasoning tokens, and missed a real artist name and
    #: three wrong weekdays the diff plainly carried. gpt-5.6-sol is the
    #: seat's Sol-family model at the price tier this lane was built for; high
    #: is the effort the Claude lane already runs at. An unavailable model is a
    #: codex 400 and a non-zero exit, so the run fails (exit 3) rather than
    #: falling back; `_require_pinned_config` also checks codex's own header.
    MODEL: str = "gpt-5.6-sol"
    EFFORT: str = "high"
    #: Substrings in codex output that mean THIS seat is spent. Failing over
    #: on these is safe; failing over on any other error would hide a real bug.
    SPENT_MARKERS: tuple[str, ...] = ("hit your usage limit", "usage limit reached")
    #: Diff bytes handed to the model; over this the run refuses (see `run`).
    #: Measured Wed 30 Sep 2026: PR #4240's 519,631-byte reviewable diff took
    #: 159,969 tokens and 69 s on gpt-5.6 through a Pro seat, about 3.3 bytes
    #: per token, so 640 KB stays near 200K tokens. The old 320 KB cap refused
    #: every PR carrying a large recorded fixture or register migration, which
    #: left the Codex GitHub app as the only reviewer for them.
    MAX_DIFF_BYTES: int = 640_000
    #: Findings posted per run. A reviewer that opens 60 threads is not read.
    MAX_FINDINGS: int = 12
    #: Seconds for one codex run. Generous: a large diff at high reasoning
    #: effort has been observed past ten minutes.
    CODEX_TIMEOUT_S: int = 1200


_MODEL_LINE = re.compile(r"^model:\s*(\S+)", re.MULTILINE)
_EFFORT_LINE = re.compile(r"^reasoning effort:\s*(\S+)", re.MULTILINE)
_SESSION_LINE = re.compile(r"^session id:\s*([0-9a-f-]{36})", re.MULTILINE)
_TOKENS_LINE = re.compile(r"tokens used[:\s]+([\d,]+)", re.IGNORECASE)
#: codex's own wording, e.g. "try again at Sep 10th, 2026 8:59 PM".
_RESET_AT = re.compile(r"try again at ([^.\n]+)", re.IGNORECASE)


def _existing_sol_review(pr: str, sha: str) -> bool:
    reviews = _paginated_json_list(f"repos/{REPO}/pulls/{pr}/reviews")
    # A PENDING or DISMISSED marker review is not coverage, so it must not skip the run.
    return any(
        str(r.get("state") or "").upper() in SUBMITTED_REVIEW_STATES
        and is_sol_artifact((r.get("user") or {}).get("login", ""), r.get("body") or "", sha)
        for r in reviews
    )


# ----- the model ----------------------------------------------------------


def _codex_argv() -> list[str]:
    """The codex invocation, read-only and with no route to the API.

    `--sandbox read-only` because a reviewer has no business editing the tree.
    `--skip-git-repo-check` because it runs from a scratch directory, not a
    checkout: the diff arrives in the prompt, so a repo would only tempt the
    model into reading a working tree that is not the PR's.
    """
    return [
        "codex",
        "exec",
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        "-m",
        CFG.MODEL,
        "-c",
        f"model_reasoning_effort={CFG.EFFORT}",
    ]


def _is_local_seat(seat: str, hostname: str | None = None) -> bool:
    """Whether `seat` executes directly on the current configured host."""
    if seat == "local":
        return True
    elif seat in local_seat_hosts():  # noqa: RET505 - seat kinds stay explicit.
        return (hostname or socket.gethostname()) in local_seat_hosts()[seat]
    return False


def _seat_argv(seat: str, hostname: str | None = None) -> list[str]:
    """The direct or SSH argv selected by the inspectable seat registry."""
    if _is_local_seat(seat, hostname):
        return _codex_argv()
    elif seat:  # noqa: RET505 - local and remote seat kinds stay explicit.
        remote_prefix = 'export PATH="$HOME/.local/bin:$PATH"; cd /tmp && env -u OPENAI_API_KEY '
        return [
            "ssh",
            "-o",
            "ConnectTimeout=15",
            seat,
            remote_prefix + " ".join(_codex_argv()),
        ]
    raise TriageError("seat must name a configured local alias or an SSH host")


def _run_seat(seat: str, prompt: str) -> subprocess.CompletedProcess[str]:
    if _is_local_seat(seat):
        env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
        # CODEX_HOME is set HERE, deterministically, rather than trusted from
        # whatever the caller's shell happened to export. A stale ambient
        # CODEX_HOME pointing at an expired seat used to fail silently into a
        # 401; this fails explicitly (coverage MISS) or picks a live seat.
        try:
            codex_home, weekly_pct = select_codex_home()
        except CodexHomeUnavailable as exc:
            raise TriageError(f"coverage MISS: {exc}") from exc
        env["CODEX_HOME"] = codex_home
        print(f"[sol-review] local seat: CODEX_HOME={codex_home} ({weekly_pct}% weekly used)")
        return subprocess.run(
            _seat_argv(seat),
            input=prompt,
            capture_output=True,
            text=True,
            cwd="/tmp",
            env=env,
            timeout=CFG.CODEX_TIMEOUT_S,
            check=False,
        )
    elif seat:  # noqa: RET505 - local and remote seat kinds stay explicit.
        return subprocess.run(
            _seat_argv(seat),
            input=prompt,
            capture_output=True,
            text=True,
            timeout=CFG.CODEX_TIMEOUT_S,
            check=False,
        )
    raise TriageError("seat must name a configured local alias or an SSH host")


def _seat_error_location(seat: str, returncode: int) -> str:
    """Describe an execution failure without misattributing a Codex error to SSH."""
    if _is_local_seat(seat):
        return f"local seat {seat}"
    elif returncode == 255:  # noqa: RET505 - failure kinds stay explicit.
        return f"remote seat {seat}; configure SSH for host {seat} before retrying"
    elif seat:
        return f"remote seat {seat}"
    raise TriageError("seat must name a configured local alias or an SSH host")


def _seat_unreachable(seat: str, returncode: int, output: str) -> str | None:
    """Whether this looks like ssh could not reach the remote seat.

    ssh exits 255 when the host alias does not resolve or the connection is refused.
    A remote Codex process that exits 255 is indistinguishable from that on this
    lane; 255 is treated as the SSH-level unreachable signal for non-local seats.
    """
    if _is_local_seat(seat):
        return None
    if returncode != 255:
        return None
    tail = output.rstrip()[-200:] if output.strip() else "(no output)"
    return f"skipped seat {seat}: unreachable (ssh exit 255): {tail}"


def _seat_is_spent(output: str) -> bool:
    """A wall is codex's own `ERROR:` line, never text the prompt echoes back.

    codex echoes the whole prompt to stderr, diff included. Scanning all of it
    read a diff context line quoting `SPENT_MARKERS` as a refusal and threw
    away every review of PR #4544, a run that exited 0 with a parsed result
    (Thu 1 Oct 2026). Diff lines always start with `+`, `-`, ` ` or `@@`, so
    a line-start `ERROR:` is codex speaking. Same class as the Claude lane's
    #1394 fix, which never reached this lane."""
    lowered = _codex_errors(output).lower()
    return any(m in lowered for m in CFG.SPENT_MARKERS)


def _codex_errors(output: str) -> str:
    """codex's own `ERROR:` lines: the only text that may describe a refusal."""
    return "\n".join(line for line in output.splitlines() if line.startswith("ERROR:"))


def require_pinned_config(output: str) -> str:
    """The model codex says it ran, refused unless it is the pinned model at the
    pinned effort. codex prints both in its session header before the prompt
    echo, so the FIRST match is codex's own, never a line of the diff."""
    ran = {"model": first_group(_MODEL_LINE, output), "effort": first_group(_EFFORT_LINE, output)}
    pinned = {"model": CFG.MODEL, "effort": CFG.EFFORT}
    if ran != pinned:
        raise TriageError(
            f"codex ran {ran}, but this lane pins {pinned}. A review at a configuration "
            "nobody chose is not posted; fix the seat or the pin."
        )
    return ran["model"]


@dataclass(frozen=True)
class TokenUsage:
    """codex's per-turn token record, read from the session rollout it writes.

    `tokens used` on stdout is NOT the input size: it is uncached input plus
    output (PR #5968's Sol run printed 1,068 for 38,155 input tokens, 37,632 of
    them cached, plus 545 output), which read as "the model never saw the diff".
    """

    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_output_tokens: int

    def line(self) -> str:
        return (
            f"input={self.input_tokens} cached={self.cached_input_tokens} "
            f"output={self.output_tokens} reasoning={self.reasoning_output_tokens}"
        )


def token_usage_from_rollout(rollout: str) -> TokenUsage:
    """The last `token_count` total in a codex session rollout (JSONL)."""
    totals = [
        info["total_token_usage"]
        for line in rollout.splitlines()
        if line.strip()
        for event in [json.loads(line)]
        if (event.get("payload") or {}).get("type") == "token_count"
        for info in [(event.get("payload") or {}).get("info")]
        if info and info.get("total_token_usage")
    ]
    if not totals:
        raise TriageError("the session rollout holds no token_count record")
    last = totals[-1]
    return TokenUsage(
        input_tokens=int(last["input_tokens"]),
        cached_input_tokens=int(last["cached_input_tokens"]),
        output_tokens=int(last["output_tokens"]),
        reasoning_output_tokens=int(last["reasoning_output_tokens"]),
    )


def _read_rollout(seat: str, session_id: str) -> str:
    """The session rollout codex wrote for `session_id`, on the seat that ran it."""
    pattern = f"sessions/*/*/*/rollout-*-{session_id}.jsonl"
    if _is_local_seat(seat):
        found = [p for home in CANDIDATE_HOMES for p in Path(home).glob(pattern)]
        if len(found) != 1:
            raise TriageError(f"expected one rollout for session {session_id}, found {len(found)}")
        return found[0].read_text()
    elif seat:  # noqa: RET505 - local and remote seat kinds stay explicit.
        # Exactly one match, as on the local branch: a glob that matched two
        # rollouts would concatenate them and report the wrong turn's tokens.
        remote = (
            f'set -- "${{CODEX_HOME:-$HOME/.codex}}"/{pattern}; '
            'if [ "$#" -ne 1 ] || [ ! -f "$1" ]; then echo "expected one rollout, found $#" >&2; exit 3; fi; '
            'cat "$1"'
        )
        proc = subprocess.run(
            ["ssh", "-o", "ConnectTimeout=15", seat, remote],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            raise TriageError(f"reading the rollout on {seat} failed: {proc.stderr.strip()[-300:]}")
        return proc.stdout
    raise TriageError("seat must name a configured local alias or an SSH host")


def token_breakdown(seat: str, output: str) -> str:
    """Input, cached and output tokens for the log line, or UNKNOWN with the reason.

    A log line, not a gate: a rollout that cannot be read is reported as
    UNKNOWN and never as a number."""
    session_id = first_group(_SESSION_LINE, output)
    if session_id == "unknown":
        return "UNKNOWN (codex printed no session id)"
    try:
        return token_usage_from_rollout(_read_rollout(seat, session_id)).line()
    except (TriageError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        return f"UNKNOWN ({exc})"


def reported_tokens(output: str) -> str:
    """codex's own token count. It prints it AFTER echoing the prompt, so a diff
    quoting a count matches first; the last match is codex's."""
    return (_TOKENS_LINE.findall(output) or ["unknown"])[-1]


def seat_wall_report(seat: str, output: str) -> str:
    """What a usage-limit refusal from `seat` actually tells us.

    IT DOES NOT TELL US THE SEAT IS EMPTY, and calling it that sends a merge
    lane away to declare a PR permanently blocked. Measured on nucbox-wsl,
    Fri 5 Sep 2026, all on one seat:

        07:00Z  full review of #1226, 43,182 tokens        accepted
        08:05Z  full review of #1227, 67,825-byte prompt   usage limit
        09:20Z  the SAME 67,825-byte prompt, 47,725 tokens accepted
        09:55Z  full review of #1227                       usage limit
        10:05Z  one-line prompt                            accepted

    The identical request was refused and then accepted 75 minutes later, so
    the wall is INTERMITTENT, not a property of the request. The likely reason
    is contention: nucbox's own merge residents run Codex on this same seat
    every tick, so the window's remainder moves under the lane. A retry is
    therefore the right next move, and "the seat is out of quota" is the wrong
    conclusion to hand a merge lane. The reset time, when codex names one, is
    passed through verbatim rather than paraphrased.
    """
    when = first_group(_RESET_AT, _codex_errors(output)).strip().strip('".')
    reset = f" Codex names a reset at {when}." if when != "unknown" else ""
    return (
        f"seat {seat} refused this request with a usage limit.{reset} That refusal is "
        "intermittent, not proof the seat is empty: the identical request has been "
        "accepted on this seat after being refused, because other agents share the "
        "window. Retry before calling the PR blocked."
    )


def review_with_codex(prompt: str, seat: str) -> tuple[str, str, str]:
    """Run the review. Returns (output, seat used, model reported).

    Under `--seat auto` a spent seat fails over to the next SUBSCRIPTION seat,
    which is a different quota bucket on the same billing route. An unreachable
    remote SSH seat (exit 255) is skipped and the next seat is tried. It never
    falls back to an API key: the child environment has none, by construction.
    Any other non-zero exit, and any failure on an explicit `--seat`, is raised.
    """
    auto = seat == "auto"
    seats = configured_seats() if auto else (seat,)
    skipped: list[str] = []
    for candidate in seats:
        proc = _run_seat(candidate, prompt)
        output = proc.stdout + proc.stderr
        if _seat_is_spent(output):
            skipped.append(seat_wall_report(candidate, output))
            print(f"[sol-review] {skipped[-1]}")
            continue
        unreachable = _seat_unreachable(candidate, proc.returncode, output)
        if unreachable is not None and auto:
            skipped.append(unreachable)
            print(f"[sol-review] {unreachable}")
            continue
        if proc.returncode != 0:
            location = _seat_error_location(candidate, proc.returncode)
            raise TriageError(
                f"codex on {location} exited {proc.returncode}: {output[-800:]}"
            )
        return output, candidate, first_group(_MODEL_LINE, output)
    raise TriageError(
        "no seat accepted this review. "
        + " ".join(skipped)
        + " Nothing here is a reason to use an OpenAI API key."
    )


# ----- posting ------------------------------------------------------------


def summary_body(
    sha: str,
    seat: str,
    model: str,
    findings: list[Finding],
    carried: list[Finding],
    unreviewed: list[str],
) -> str:
    counts = {s: sum(1 for f in findings if f.severity == s) for s in sorted(BADGE_COLORS)}
    tally = ", ".join(f"{s} {n}" for s, n in counts.items() if n)
    noun = "finding" if len(findings) == 1 else "findings"
    head = f"Sol review of `{sha[:10]}`: {len(findings)} {noun}" + (
        f" ({tally})." if tally else "."
    )
    lines = [
        head,
        "",
        # The model is REPORTED, never asserted. The lane does not pass `-m`,
        # so the seat's own default decides which model ran; printing a family
        # name here would claim a model this run cannot verify. Sol's own
        # review of this file, P1 (Fri 5 Sep 2026).
        f"Codex CLI model `{model}` on the `{seat}` ChatGPT subscription seat, standing in "
        "for the Codex GitHub app while its quota window is exhausted (issue #1211).",
        "",
        "P0/P1 findings are BLOCKING and must be FIXED or REBUTTED before merge. "
        "P2/P3 are NON-BLOCKING. Every thread still needs one of the three terminal "
        "states (see AGENTS.md).",
    ]
    if carried:
        lines += ["", CARRIED_FINDINGS_HEADER]
        for f in carried:
            lines += carried_finding_lines(f)
    lines += unreviewed_note(unreviewed)
    lines += ["", marker(sha, seat, model, skipped=frozenset(unreviewed))]
    return "\n".join(lines)


# ----- canary (no GitHub IO, no posting) ----------------------------------


def review_diff(
    pr: str,
    sha: str,
    title: str,
    body: str,
    diff: str,
    *,
    seat: str = "auto",
    withheld: list[str] | None = None,
) -> list[Finding]:
    """Run build_prompt, review_with_codex, require_pinned_config, and parse_findings only."""
    dropped = withheld or []
    if len(diff.encode()) > CFG.MAX_DIFF_BYTES:
        raise TriageError(
            f"fixture diff is {len(diff.encode())} bytes, over the {CFG.MAX_DIFF_BYTES} limit"
        )
    run_id = uuid.uuid4().hex[:12]
    prompt, _ = build_prompt(
        pr,
        sha,
        title,
        diff,
        ReviewPromptConfig(
            run_id=run_id,
            max_diff_bytes=CFG.MAX_DIFF_BYTES,
            max_findings=CFG.MAX_FINDINGS,
            fence=SOL_FENCE,
            withheld=dropped,
        ),
        body=body,
    )
    output, _, _ = review_with_codex(prompt, seat)
    require_pinned_config(output)
    return parse_findings(output, run_id, SOL_FENCE, CFG.MAX_FINDINGS)


# ----- CLI ----------------------------------------------------------------


def run(pr: str, seat: str, dry_run: bool, force: bool, at_sha: str | None) -> int:
    sha = review_head(pr, at_sha, dry_run)
    print(f"[sol-review] PR #{pr} pinned at {sha}" + (" (replayed earlier head)" if at_sha else ""))
    if at_sha is None and not force and _existing_sol_review(pr, sha):
        print(
            f"[sol-review] a Sol review already exists for {sha}; nothing to do (--force to redo)"
        )
        return 0
    title, body = pr_title_and_body(pr)
    diff, unreviewed = reviewable_diff(pr, at_sha)
    skipped = frozenset(unreviewed)
    if unreviewed:
        print(f"[sol-review] not reviewed, generated data: {', '.join(unreviewed)}")
    # A REVIEW OF PART OF A DIFF MAY NOT CERTIFY THE WHOLE PUSH. Truncating and
    # saying so in prose still posts a current-head marker, and coverage reads
    # the marker, not the prose -- the same "honest denominator" failure this
    # repo already has a rule about. So an oversized diff is a refusal, and the
    # PR goes to a human or to a smaller split. Sol's own review of this file,
    # P1 (Fri 5 Sep 2026).
    if len(diff.encode()) > CFG.MAX_DIFF_BYTES:
        raise TriageError(
            f"PR #{pr}'s diff is {len(diff.encode())} bytes, over the "
            f"{CFG.MAX_DIFF_BYTES} limit. A partial review must not certify the whole "
            "push, so nothing was run. Split the PR or review it another way."
        )
    run_id = uuid.uuid4().hex[:12]
    prompt, _ = build_prompt(
        pr,
        sha,
        title,
        diff,
        ReviewPromptConfig(
            run_id=run_id,
            max_diff_bytes=CFG.MAX_DIFF_BYTES,
            max_findings=CFG.MAX_FINDINGS,
            fence=SOL_FENCE,
            withheld=unreviewed,
        ),
        body=body,
    )
    output, used, _ = review_with_codex(prompt, seat)
    model = require_pinned_config(output)
    findings = parse_findings(output, run_id, SOL_FENCE, CFG.MAX_FINDINGS)
    print(
        f"[sol-review] seat={used} model={model} effort={CFG.EFFORT} "
        f"tokens: {token_breakdown(used, output)} (codex total line: {reported_tokens(output)}) "
        f"findings={len(findings)}"
    )
    for finding in findings:
        anchor = f"{finding.path}:{finding.line}" if finding.line else finding.path
        print(f"  {finding.verdict} {finding.severity} {anchor} -- {finding.title}")
    if dry_run:
        print("[sol-review] dry run; nothing posted")
        return 0
    inline, carried = split_by_anchor(findings, anchorable_lines(diff))
    lane_marker = marker(sha, used, model, skipped=skipped)
    summary = summary_body(sha, used, model, findings, carried, unreviewed)
    print(f"[sol-review] {len(carried)} finding(s) carried in the summary, none dropped")
    url = post_review(pr, sha, summary, inline, lane_marker, "[sol-review]")
    print(f"[sol-review] {url}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sol-review", description=__doc__)
    parser.add_argument("pr")
    parser.add_argument(
        "--seat", default="auto", help="auto | local | an ssh host with a codex seat"
    )
    parser.add_argument("--dry-run", action="store_true", help="review and print, post nothing")
    parser.add_argument("--force", action="store_true", help="re-review a head already covered")
    parser.add_argument("--at-sha", help="replay an EARLIER full head SHA; requires --dry-run")
    args = parser.parse_args(argv)
    try:
        return run(args.pr, args.seat, args.dry_run, args.force, args.at_sha)
    except TriageError as exc:
        print(f"[sol-review] FAILED: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
