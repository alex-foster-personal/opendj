"""Claude review lane: run Claude over a PR diff and post the findings as
review threads, when neither Codex nor Sol can.

WHY THIS EXISTS. `review_coverage.EXPECTED_REVIEWERS` named Codex alone until
the GitHub app's quota ran out at about 18:30Z on Thu 4 Sep 2026 (issue
#1211); Sol was added as a second route on a ChatGPT subscription seat. By
Sun 6 Sep 2026 BOTH of Sol's seats were walled as well, with a stated reset of
Thu 11 Sep, so every named reviewer was down at once. The gate then reported
MISS on every new PR head, which is exactly what it should do and also means
nothing can merge for five days. Claude is a third route to the same thing on
a quota bucket neither of the other two shares. the maintainer authorized it on
Sun 6 Sep 2026.

The mechanics are `review_lane.py`, shared with the Sol lane and not copied:
head pinning, diff fetch, anchoring, the reply contract, posting. What is
here is only what differs -- reaching Claude, reading what it charged, and
the wording of the summary this reviewer signs.

WHAT MAKES THIS A REVIEW AND NOT A COMMENT-SPRAYER (each rule enforced in
`review_lane`, restated here because a reader of this file needs them):

  Pinned head, taken from `git ls-remote` and confirmed against the PR object,
  and re-read after the model run so a push mid-review cannot be certified.

  Idempotent per head. A Claude review already present for this exact SHA
  means the work is done; re-running posts nothing. This matters more here
  than on the other lanes: a run costs the maintainer's own Claude allowance, so a loop
  that re-reviews an unchanged head is spending real money for no new
  information. Run it ONCE per head.

  Severity drives the verdict, mechanically. The model chooses P0-P3;
  `review_lane.Finding` derives BLOCKING/NON-BLOCKING from it. Letting the
  model emit both halves independently means the day it writes "P1
  NON-BLOCKING" the merge gate tiers a blocker as debt-loggable.

  A partial review may not certify a whole push, so an oversized diff is a
  refusal, not a truncation.

EXIT CODES ARE THE POINT OF THIS LANE'S FAILURE PATH. 0 means a review
happened, including a review that found nothing. 3 means the review could NOT
be performed -- quota, CLI error, oversized diff, a reply that broke the
contract -- and it is deliberately distinct so a caller can never read "I
could not look" as "I looked and found no problems".

Requirements (mini-PRD):
  / Post one review thread per finding, verdict and P-level leading the body.
    [if a finding posts without a P-level or verdict then broken]
  / Derive the verdict from the severity, never from the model's own wording.
    [if a P1 can post as NON-BLOCKING then broken]
  / Skip a head that already carries a Claude review, unless forced.
    [if re-running doubles the threads then broken]
  / A run that could not review exits 3, never 0.
    [if a quota wall or a CLI error exits 0 then broken]
  / Report the model that actually answered, never the alias asked for.
    [if the marker names `opus` rather than the resolved model id then broken]
  / Authenticate the child via an env token or a keychain login, never
    neither, and never invent one when both are missing (issue #1416).
    [if a Mac with only a keychain login refuses before the CLI then broken]
    [if both an env token and a keychain login are absent then a run must
    refuse before the CLI, naming both]

Usage:
    python -m scripts.claude_review <PR> [--model opus] [--effort high]
                                         [--dry-run] [--force]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid

try:
    from scripts.review_gh import TriageError, _paginated_json_list
except ModuleNotFoundError as exc:
    if exc.name == "scripts":
        raise SystemExit("uv run --no-sync python -m scripts.claude_review") from None
    raise
from scripts.review_claude import is_claude_artifact, marker
from scripts.review_control_plane_carry import SUBMITTED_REVIEW_STATES
from scripts.review_debt_match import add_suppressed_summary
from scripts.review_lane import (
    BADGE_COLORS,
    CARRIED_FINDINGS_HEADER,
    REPO,
    Finding,
    anchorable_lines,
    carried_finding_lines,
    debt_logged_findings,
    parse_findings,
    post_review,
    pr_title_and_body,
    review_head,
    reviewable_diff,
    split_by_anchor,
    unreviewed_note,
)
from scripts.review_ledger import LedgerReadError, debt_text_at
from scripts.review_prompt import CLAUDE_FENCE, ReviewPromptConfig, build_prompt

TAG = "[claude-review]"


class CFG:
    """Everything a reader needs to see to predict what a run will do."""

    #: Model alias handed to the CLI. An ALIAS, not a pinned id, because the
    #: CLI resolves it against the account's current entitlements; the id that
    #: actually answered is read back out of the run and is what the marker
    #: records. Opus because a reviewer that misses a P0 costs more than the
    #: tokens a cheaper tier saves.
    MODEL: str = "opus"
    #: Reasoning effort. Bounded on purpose: this bills the maintainer's own Claude
    #: allowance, and a diff-reading task is not the shape that pays for max.
    EFFORT: str = "high"
    #: Diff bytes handed to the model. Over this the run REFUSES rather than
    #: truncating, because a review of part of a diff must not certify the
    #: whole push -- the same rule the Sol lane learned (P1, Fri 5 Sep 2026).
    MAX_DIFF_BYTES: int = 320_000
    #: Findings posted per run. A reviewer that opens 60 threads is not read.
    MAX_FINDINGS: int = 12
    #: Seconds for one review. Generous: a large diff at high effort has been
    #: observed past ten minutes on the sibling lane.
    CLAUDE_TIMEOUT_S: int = 1800
    #: Substrings that mean THIS account's allowance is spent. Unlike Sol,
    #: there is no second seat to fail over to, so this is reported and the
    #: run exits 3; it never degrades into a review that did not happen.
    SPENT_MARKERS: tuple[str, ...] = (
        "usage limit reached",
        "hit your usage limit",
        "exceeded your account's rate limit",
        "insufficient credit",
    )
    #: Environment variables stripped from the child. `ANTHROPIC_API_KEY`
    #: because the lane must bill the subscription this Mac is signed in to
    #: and never an API key that may be exported for something else -- the
    #: same guard the Sol lane applies to `OPENAI_API_KEY`, and for the same
    #: reason: the precedence between an exported key and the stored
    #: credentials is not authoritatively documented, so it is guarded rather
    #: than trusted.
    #: `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL` travel with the key for
    #: the same reason: either one can point the child at a different billing
    #: route or gateway, and a lane that must bill THIS Mac's subscription
    #: cannot leave that to whatever the parent shell happened to export (the
    #: lane's own review of this file, P2, Sun 6 Sep 2026).
    STRIPPED_ENV: tuple[str, ...] = (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
    )
    #: Exact names of session-scoped variables stripped from the child,
    #: because this lane is often invoked FROM a Claude Code session and
    #: those variables name the PARENT process; inheriting them points a
    #: fresh review at another session's plumbing. `spawn-worker.sh` unsets
    #: the same set for the same reason.
    #: This is a DENYLIST, not a `CLAUDE_CODE_` prefix wildcard: an earlier
    #: cut used the wildcard and it also matched `CLAUDE_CODE_OAUTH_TOKEN`,
    #: the credential itself, so every review launched with no way to
    #: authenticate, fell back to whatever default OAuth identity existed on
    #: the host, and that identity was not entitled (403 oauth_org_not_allowed,
    #: issue #1409). The credential is not session-scoped and must survive.
    STRIPPED_ENV_NAMES: tuple[str, ...] = (
        "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_CHILD_SESSION",
        "CLAUDE_PID",
    )
    #: Prefixes of session-scoped variables stripped from the child: the
    #: session id and the messaging socket/token, never anything else under
    #: `CLAUDE_CODE_` -- in particular never `CLAUDE_CODE_OAUTH_TOKEN`.
    STRIPPED_ENV_PREFIXES: tuple[str, ...] = (
        "CLAUDE_CODE_SESSION",
        "CLAUDE_CODE_MESSAGING_",
    )
    #: The preferred credential: everything under `STRIPPED_ENV` is
    #: deliberately removed above, so a run that has this DOES authenticate
    #: as this Mac's subscription via the env token, passed through to the
    #: child unchanged. A run that lacks it is not automatically unauthenticated
    #: though -- `_auth_source` also accepts a keychain login, because on a
    #: Mac signed in via `claude auth status` -> `loggedIn: true` (no env
    #: token ever set, and a Doppler-issued setup-token that Anthropic itself
    #: rejects -- "Your organization has disabled Claude subscription access
    #: for Claude Code", verified Sun 6 Sep 2026 22:00Z) the keychain is the
    #: only real option, and it is exactly what every other `claude`
    #: invocation on this Mac already uses. Checked before the CLI runs so
    #: that failure is loud and names BOTH options, rather than surfacing as
    #: an opaque API error minutes later (issue #1409) or refusing outright on
    #: a Mac that could have reviewed just fine (issue #1416).
    REQUIRED_ENV: str = "CLAUDE_CODE_OAUTH_TOKEN"


def _existing_claude_review(pr: str, sha: str) -> bool:
    reviews = _paginated_json_list(f"repos/{REPO}/pulls/{pr}/reviews")
    # A PENDING or DISMISSED marker review is not coverage, so it must not skip the run.
    return any(
        str(r.get("state") or "").upper() in SUBMITTED_REVIEW_STATES
        and is_claude_artifact((r.get("user") or {}).get("login", ""), r.get("body") or "", sha)
        for r in reviews
    )


# ----- the model ----------------------------------------------------------


def _claude_argv(model: str, effort: str) -> list[str]:
    """The `claude` invocation: one non-interactive turn, no tools, no state.

    `--restricted` removes the tools that run commands or code and ignores
    user, project and local settings files, so a review cannot edit a tree, and
    so this machine's hooks (which speak, and gate writes) do not fire inside a
    reviewer. `--strict-mcp-config` and `--disable-slash-commands` remove the
    other two ways outside configuration reaches the run. Nothing is needed:
    the diff arrives in the prompt, and a reviewer that reads a working tree
    would be reading a tree that is not the PR's.

    `--permission-mode dontAsk` denies anything that would prompt instead of
    waiting for an answer nobody is there to give; a lane that can hang is a
    lane that silently holds a merge queue.

    That flag was `--permission-prompts none` until the CLI dropped it. The
    lane then failed CLOSED, exit 3, `unknown option` -- correct behavior,
    but it went unnoticed because nothing exercised the argv until a PR
    needed the third reviewer and found the lane dead (PR #1648, Thu 10 Sep
    2026). `tests/scripts/test_claude_review_argv.py` now asserts the
    INSTALLED cli accepts every flag emitted here, so the next rename is a
    red test rather than a discovery made under merge pressure.
    """
    return [
        "claude",
        "--print",
        "--model",
        model,
        "--effort",
        effort,
        "--restricted",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--no-session-persistence",
        "--permission-mode",
        "dontAsk",
        # STREAM-JSON, not `json`, for ONE reason: the streamed transcript
        # carries an `assistant` record naming the model that wrote the reply,
        # and the single-record `json` form does not. Its `modelUsage` map is
        # NOT that answer -- a real run's map held BOTH `claude-haiku-4-5` and
        # `claude-opus-5` (measured Sun 6 Sep 2026), because the CLI makes a
        # small auxiliary call of its own, and reading "the first key" named
        # the auxiliary model as the reviewer. `--verbose` is what makes the
        # CLI emit those records under `--print`.
        "--output-format",
        "stream-json",
        "--verbose",
    ]


def _child_env() -> dict[str, str]:
    return {
        k: v
        for k, v in os.environ.items()
        if k not in CFG.STRIPPED_ENV
        and k not in CFG.STRIPPED_ENV_NAMES
        and not k.startswith(CFG.STRIPPED_ENV_PREFIXES)
    }


def _records(stdout: str) -> list[dict]:
    """The JSON Lines the CLI streamed, skipping any non-JSON noise around them."""
    records = []
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def _spent(text: str) -> bool:
    lowered = text.lower()
    return any(m in lowered for m in CFG.SPENT_MARKERS)


def _read_result(stdout: str) -> tuple[str, str, dict]:
    """Unpack the streamed transcript, refusing anything that is not a result.

    An `is_error` result, a non-success subtype, or an empty reply are all
    ways for a run to end without a review, and every one of them would
    otherwise reach the parser as a reply with no findings block. That is the
    right failure either way, but the message a caller sees should say WHAT
    went wrong rather than blaming the reply contract.

    THE MODEL IS TAKEN FROM THE ASSISTANT RECORDS, not from the result's
    `modelUsage` map. Measured Sun 6 Sep 2026: a real run's map held
    `claude-haiku-4-5-20251001` alongside `claude-opus-5`, because the CLI
    makes an auxiliary call of its own, and the first key of that map is not
    the model that wrote the review. The first posted review of PR #1382
    carried `model=claude-haiku-4-5-20251001` in its marker for exactly this
    reason while the review itself was written by Opus. Every distinct model
    that produced an assistant turn is named, so a run that switched models
    mid-way says so instead of reporting whichever one spoke last.
    """
    records = _records(stdout)
    finals = [r for r in records if r.get("type") == "result"]
    if not finals:
        raise TriageError(f"claude printed no result record: {stdout[-800:]}")
    payload = finals[-1]
    if payload.get("is_error") or payload.get("subtype") != "success":
        raise TriageError(
            f"claude ended {payload.get('subtype')!r} (api_error_status="
            f"{payload.get('api_error_status')!r}); nothing was reviewed"
        )
    reply = str(payload.get("result") or "")
    if not reply.strip():
        raise TriageError("claude returned an empty reply; nothing was reviewed")
    models = []
    for record in records:
        model = (record.get("message") or {}).get("model")
        if record.get("type") == "assistant" and model and model not in models:
            models.append(model)
    if not models:
        # A review whose author cannot be named must not certify a head: the
        # marker would then claim a model no record supports.
        raise TriageError(
            "the transcript names no model for any assistant turn, so this run cannot "
            "say which model reviewed; nothing was posted"
        )
    usage = payload.get("usage") or {}
    record = {
        "model": "+".join(models),
        "cost_usd": payload.get("total_cost_usd"),
        "duration_s": round((payload.get("duration_ms") or 0) / 1000, 1),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_read_tokens": usage.get("cache_read_input_tokens"),
        "cache_write_tokens": usage.get("cache_creation_input_tokens"),
    }
    return reply, record["model"], record


def _failure_text(stdout: str, stderr: str) -> str:
    """Text that may explain a FAILED run, with any model reply excluded.

    THE REPLY MUST NEVER BE SCANNED FOR QUOTA PHRASES. Measured live on this
    lane's own PR (#1394, Sun 6 Sep 2026): the review succeeded, and the
    findings quoted `SPENT_MARKERS` out of the diff they were reviewing, so a
    scan of the whole transcript declared the account walled and threw a real
    six-minute review away. It is the same shape as `review_lane.COVERAGE_POISON`
    one level up -- reviewer prose legitimately contains the vocabulary the
    machinery greps for -- and the fix is the same: never let a reviewer's own
    words be read as machinery.

    So the reply is excluded structurally rather than filtered, in BOTH shapes
    a failed run takes. An earlier cut returned the whole transcript when there
    was no result record, on the reasoning that a run which produced no result
    produced no reply -- but a run killed or timed out mid-stream leaves
    assistant text behind and no result, which is exactly the case that branch
    handles. The lane's own review of this file found it (P2, Sun 6 Sep 2026).
    """
    noise = [raw for raw in stdout.splitlines() if not raw.strip().startswith("{")]
    finals = [r for r in _records(stdout) if r.get("type") == "result"]
    if not finals:
        # No result record: a killed or timed-out run. Everything except the
        # assistant records is the CLI's own, and those are already excluded
        # because only non-JSON noise is kept here.
        return "\n".join([stderr, *noise])
    final = finals[-1]
    if final.get("is_error") or final.get("subtype") != "success":
        return "\n".join([stderr, *noise, json.dumps(final)])
    return stderr


def wall_report(output: str) -> str:
    """What a usage-limit refusal from this account actually means here.

    There is no second seat: the Codex app and both Sol seats are what this
    lane is standing in for. So the honest report is that the review did not
    happen and the run exits 3 -- never a quiet 0, which a merge lane would
    read as a clean review. The reset time, when the CLI names one, is passed
    through verbatim rather than paraphrased.
    """
    return (
        "this Mac's Claude allowance refused the request with a usage limit, and this "
        "lane has no second seat to fail over to. Nothing was posted and the PR is NOT "
        f"covered. The CLI said: {output.strip()[-400:]}"
    )


def _run_claude_auth_status(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Runs `claude auth status` -- the same `claude` binary the review
    invocation below resolves -- under `env`, the SAME environment the
    review child gets (`_child_env()`'s output), never the parent's. The
    question this probes is whether the CHILD can authenticate, and the
    parent can hold a credential in a variable `_child_env` strips (an
    `ANTHROPIC_API_KEY` or a `CLAUDE_CODE_*` name); probing with the parent
    environment would then report a login the child has no way to use,
    silently reopening #1409 under a different name. `--json` is pinned
    explicitly rather than relied on as a default: verified against
    `claude auth status --help` on this Mac (`claude --version` 2.1.259),
    `--json` is both an explicit flag and the current default, and pinning
    it survives a future CLI where the default changes.

    Isolated into its own function so a test can monkeypatch this ONE call
    rather than the process-wide `subprocess.run`, which the real review
    invocation also uses and must never be reached when there is no way to
    authenticate.
    """
    return subprocess.run(
        ["claude", "auth", "status", "--json"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
    )


def _keychain_login_ok(env: dict[str, str]) -> tuple[bool, str]:
    """(True, "") when `claude auth status`, run under `env`, reports an
    active keychain login, else (False, <what was checked and what it said>).

    `env` is threaded through from `_auth_source` rather than read from the
    parent process here, so the probe and the review invocation it is
    gating always see the same environment.

    Every way this can fail to confirm a login -- the command missing or
    timing out, a non-zero exit, unparseable stdout, `loggedIn` absent or
    false -- returns False rather than raising, so `_auth_source` is the one
    place that decides whether the overall precondition is met and the one
    place that writes the error message. The detail string travels with the
    False so that message names the actual failure instead of a generic "no
    keychain login".
    """
    try:
        proc = _run_claude_auth_status(env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"`claude auth status` could not be run: {exc}"
    if proc.returncode != 0:
        return False, (
            f"`claude auth status` exited {proc.returncode}: "
            f"{(proc.stdout + proc.stderr).strip()[-400:]}"
        )
    try:
        status = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return False, f"`claude auth status` printed non-JSON output: {proc.stdout.strip()[-400:]}"
    if status.get("loggedIn") is not True:
        return False, f"`claude auth status` reports loggedIn={status.get('loggedIn')!r}"
    return True, ""


def _auth_source(child_env: dict[str, str]) -> str:
    """"env-token" or "keychain", whichever lets the child authenticate.

    #1410 made `CFG.REQUIRED_ENV` an unconditional precondition, which broke
    this lane on any Mac that authenticates through the keychain login
    instead of an env token (issue #1416) -- before #1410 the lane stripped
    the token outright and relied on exactly that login. This restores the
    keychain path WITHOUT silently reintroducing #1409: an env token, when
    present, is still what is checked and used first, and an absent token is
    never assumed to mean "no auth" OR waved through -- it is checked against
    the keychain, and a miss on BOTH raises one error naming both.
    """
    if child_env.get(CFG.REQUIRED_ENV):
        return "env-token"
    ok, detail = _keychain_login_ok(child_env)
    if ok:
        return "keychain"
    raise TriageError(
        f"neither {CFG.REQUIRED_ENV} is set (or empty) in the environment handed to the "
        f"child, nor is there an active keychain login ({detail}). Nothing was run. "
        "Either export the credential (see spawn-worker.sh for how the fleet reads it "
        "from ~/.profile) or run `claude auth login` on this Mac."
    )


def review_with_claude(prompt: str, model: str, effort: str) -> tuple[str, str, dict]:
    """Run the review. Returns (reply text, resolved model id, usage record).

    A REVIEW IS RECOGNIZED BY THE PRESENCE OF A GOOD RESULT, not by the absence
    of error strings: `_read_result` is tried first, and only a run that failed
    that is examined for what went wrong. The other order threw away a real
    review whose findings happened to quote a quota phrase (#1394).

    The resolved model id is READ BACK from the run rather than assumed from
    the alias asked for: `--model opus` is resolved by the CLI against the
    account, and a marker naming `opus` would claim a model this run cannot
    verify.
    """
    child_env = _child_env()
    auth_source = _auth_source(child_env)
    try:
        proc = subprocess.run(
            _claude_argv(model, effort),
            input=prompt,
            capture_output=True,
            text=True,
            cwd="/tmp",
            env=child_env,
            timeout=CFG.CLAUDE_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TriageError(
            f"claude did not answer within {CFG.CLAUDE_TIMEOUT_S}s; nothing was reviewed"
        ) from exc
    try:
        reply, resolved_model, usage = _read_result(proc.stdout)
    except TriageError as failure:
        blob = _failure_text(proc.stdout, proc.stderr)
        if _spent(blob):
            raise TriageError(wall_report(blob)) from failure
        if proc.returncode != 0:
            raise TriageError(
                f"claude exited {proc.returncode}: {(proc.stdout + proc.stderr)[-800:]}"
            ) from failure
        raise
    # The discriminator `_auth_source` was built to produce (env-token vs
    # keychain) must reach the run output, not just gate whether the run
    # happens: an operator reading the log line is the one place that can
    # tell whether a Mac authenticated via its keychain rather than an env
    # token (P3, PR #1419).
    usage["auth_source"] = auth_source
    return reply, resolved_model, usage


# ----- posting ------------------------------------------------------------


def summary_body(
    sha: str,
    model: str,
    findings: list[Finding],
    carried: list[Finding],
    unreviewed: list[str],
) -> str:
    counts = {s: sum(1 for f in findings if f.severity == s) for s in sorted(BADGE_COLORS)}
    tally = ", ".join(f"{s} {n}" for s, n in counts.items() if n)
    noun = "finding" if len(findings) == 1 else "findings"
    head = f"Claude review of `{sha[:10]}`: {len(findings)} {noun}" + (
        f" ({tally})." if tally else "."
    )
    lines = [
        head,
        "",
        # The model is REPORTED, never asserted: the lane asks for an alias and
        # this is the id the run was billed under. The same rule the Sol lane
        # was corrected on (P1, Fri 5 Sep 2026).
        f"Claude CLI model `{model}` on this Mac's Claude allowance, standing in for the "
        "Codex GitHub app and the Sol seats while all three quota windows are exhausted "
        "(issue #1211).",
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
    lines += ["", marker(sha, model, skipped=frozenset(unreviewed))]
    return "\n".join(lines)


# ----- canary (no GitHub IO, no posting) ----------------------------------


def review_diff(
    pr: str,
    sha: str,
    title: str,
    body: str,
    diff: str,
    *,
    model: str = CFG.MODEL,
    effort: str = CFG.EFFORT,
    withheld: list[str] | None = None,
) -> list[Finding]:
    """Run build_prompt, review_with_claude, and parse_findings only."""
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
            fence=CLAUDE_FENCE,
            withheld=dropped,
        ),
        body=body,
    )
    reply, _, _ = review_with_claude(prompt, model, effort)
    return parse_findings(reply, run_id, CLAUDE_FENCE, CFG.MAX_FINDINGS)


# ----- CLI ----------------------------------------------------------------


def run(pr: str, model: str, effort: str, dry_run: bool, force: bool, at_sha: str | None) -> int:
    sha = review_head(pr, at_sha, dry_run)
    print(f"{TAG} PR #{pr} pinned at {sha}" + (" (replayed earlier head)" if at_sha else ""))
    if at_sha is None and not force and _existing_claude_review(pr, sha):
        print(f"{TAG} a Claude review already exists for {sha}; nothing to do (--force to redo)")
        return 0
    title, body = pr_title_and_body(pr)
    diff, unreviewed = reviewable_diff(pr, at_sha)
    skipped = frozenset(unreviewed)
    if unreviewed:
        print(f"{TAG} not reviewed, generated data: {', '.join(unreviewed)}")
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
            fence=CLAUDE_FENCE,
            withheld=unreviewed,
        ),
        body=body,
    )
    reply, resolved, usage = review_with_claude(prompt, model, effort)
    findings = parse_findings(reply, run_id, CLAUDE_FENCE, CFG.MAX_FINDINGS)
    try:
        findings, suppressed = debt_logged_findings(findings, debt_text_at(int(pr), sha))
    except LedgerReadError as exc:
        suppressed = []
        print(f"{TAG} debt ledger unreadable; all findings remain open: {exc}")
    print(
        f"{TAG} model={resolved} auth_source={usage['auth_source']} "
        f"cost_usd={usage['cost_usd']} duration_s={usage['duration_s']} "
        f"in={usage['input_tokens']} out={usage['output_tokens']} "
        f"cache_read={usage['cache_read_tokens']} cache_write={usage['cache_write_tokens']} "
        f"findings={len(findings)}"
    )
    for finding in findings:
        anchor = f"{finding.path}:{finding.line}" if finding.line else finding.path
        print(f"  {finding.verdict} {finding.severity} {anchor} -- {finding.title}")
    if dry_run:
        print(f"{TAG} dry run; nothing posted")
        return 0
    inline, carried = split_by_anchor(findings, anchorable_lines(diff))
    lane_marker = marker(sha, resolved, skipped=skipped)
    summary = add_suppressed_summary(
        summary_body(sha, resolved, findings, carried, unreviewed),
        suppressed,
        lane_marker,
    )
    print(f"{TAG} {len(carried)} finding(s) carried in the summary, none dropped")
    print(f"{TAG} {post_review(pr, sha, summary, inline, lane_marker, TAG)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="claude-review", description=__doc__)
    parser.add_argument("pr")
    parser.add_argument("--model", default=CFG.MODEL, help="model alias or id for the CLI")
    parser.add_argument("--effort", default=CFG.EFFORT, help="low | medium | high | xhigh | max")
    parser.add_argument("--dry-run", action="store_true", help="review and print, post nothing")
    parser.add_argument("--force", action="store_true", help="re-review a head already covered")
    parser.add_argument("--at-sha", help="replay an EARLIER full head SHA; requires --dry-run")
    args = parser.parse_args(argv)
    try:
        return run(args.pr, args.model, args.effort, args.dry_run, args.force, args.at_sha)
    except TriageError as exc:
        # Exit 3, never 1 and never 0: "I could not review" must not be
        # readable as "I reviewed and found nothing".
        print(f"{TAG} FAILED: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
