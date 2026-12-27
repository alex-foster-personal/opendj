"""The exact runner-route expressions ci.yml and e2e.yml carry, named once.

Several structural pins compare `runs-on` strings byte for byte. They import the
pieces from here so the merge-queue disjunct has one spelling across all of them.

MERGE_QUEUE_DISJUNCT (ADR-NEW-trunk-queue-drafts-use-a-reserved-runner-pool):
a Trunk Merge Queue draft prefers the opt-in `CI_RUNS_ON_MERGE_QUEUE` pool. A
draft is identified by all four facts, never by its branch name alone, because
any PR author controls a branch name (the P1 raised on #4227): the event is a
pull_request, the head is `trunk-merge/*`, the author is the Trunk App (REST
login `trunk-io[bot]`), and the head lives in this repository.
"""

from __future__ import annotations

TRUNK_APP_LOGIN = "trunk-io[bot]"
TRUNK_DRAFT_GUARD = (
    "(github.event_name == 'pull_request' && "
    "startsWith(github.head_ref, 'trunk-merge/') && "
    f"github.event.pull_request.user.login == '{TRUNK_APP_LOGIN}' && "
    "github.event.pull_request.head.repo.full_name == github.repository)"
)
MERGE_QUEUE_DISJUNCT = f"{TRUNK_DRAFT_GUARD} && vars.CI_RUNS_ON_MERGE_QUEUE"

#: The e2e gate's own reserve (ADR-NEW-trunk-queue-drafts-use-a-reserved-e2e-pool): a
#: Trunk draft prefers the opt-in `CI_RUNS_ON_E2E_MERGE_QUEUE`, a label set on e2e hosts,
#: never the pytest-host `mq` reserve the gate has never been proven on.
E2E_MERGE_QUEUE_DISJUNCT = f"{TRUNK_DRAFT_GUARD} && vars.CI_RUNS_ON_E2E_MERGE_QUEUE"
#: The e2e gate's switch before that route, and with it.
PRE_ROUTE_E2E_GATE = "${{ fromJSON(vars.CI_RUNS_ON_E2E || '\"ubuntu-latest\"') }}"
E2E_GATE_RUNS_ON = (
    f"${{{{ fromJSON({E2E_MERGE_QUEUE_DISJUNCT} || vars.CI_RUNS_ON_E2E || '\"ubuntu-latest\"') }}}}"
)

#: The light-pool switch every routed non-pytest job read before this route existed.
PRE_ROUTE_LIGHT = "${{ fromJSON(vars.CI_RUNS_ON_LINUX || '\"ubuntu-latest\"') }}"
#: The same switch with the merge-queue preference in front of it.
LIGHT_RUNS_ON = (
    f"${{{{ fromJSON({MERGE_QUEUE_DISJUNCT} || vars.CI_RUNS_ON_LINUX || '\"ubuntu-latest\"') }}}}"
)

#: Mon 9 Nov 2026: gate-path jobs prefer the opt-in `CI_RUNS_ON_GATE` pool before the
#: light pool (no-op until the repo variable is set). import-contracts, ci-gate, scope,
#: ci-insights, e2e verdict/trunk-quarantine, and the standalone gate workflows use it.
GATE_POOL_TAIL = "vars.CI_RUNS_ON_GATE || vars.CI_RUNS_ON_LINUX"
PRE_ROUTE_GATE = f'${{{{ fromJSON({GATE_POOL_TAIL} || \'"ubuntu-latest"\') }}}}'
GATE_RUNS_ON = (
    f"${{{{ fromJSON({MERGE_QUEUE_DISJUNCT} || {GATE_POOL_TAIL} || '\"ubuntu-latest\"') }}}}"
)

#: Frontend build jobs prefer `CI_RUNS_ON_HEAVY` before the light pool (same no-op contract).
HEAVY_POOL_TAIL = "vars.CI_RUNS_ON_HEAVY || vars.CI_RUNS_ON_LINUX"
PRE_ROUTE_HEAVY = f'${{{{ fromJSON({HEAVY_POOL_TAIL} || \'"ubuntu-latest"\') }}}}'
HEAVY_RUNS_ON = (
    f"${{{{ fromJSON({MERGE_QUEUE_DISJUNCT} || {HEAVY_POOL_TAIL} || '\"ubuntu-latest\"') }}}}"
)

#: The two Trunk upload jobs (ADR-NEW-trunk-token-jobs-self-hosted): the light route
#: with NO hosted fallback. The Actions budget refuses hosted jobs, so an unset
#: `CI_RUNS_ON_LINUX` must fail the job loudly rather than send it back there.
#: ci-insights gained the gate pool ahead of LINUX the same day (Mon 9 Nov 2026).
TOKEN_RUNS_ON = f"${{{{ fromJSON({MERGE_QUEUE_DISJUNCT} || {GATE_POOL_TAIL}) }}}}"
#: The token route minus its merge-queue disjunct (e2e trunk upload jobs stay LINUX-only).
PRE_ROUTE_TOKEN_GATE = f"${{{{ fromJSON({GATE_POOL_TAIL}) }}}}"
PRE_ROUTE_TOKEN = "${{ fromJSON(vars.CI_RUNS_ON_LINUX) }}"
TOKEN_RUNS_ON_LINUX = f"${{{{ fromJSON({MERGE_QUEUE_DISJUNCT} || vars.CI_RUNS_ON_LINUX) }}}}"

#: The `quality` ratchet job (Tue 6 Oct 2026): the light chain with the opt-in
#: `CI_RUNS_ON_QUALITY` pool ahead of `CI_RUNS_ON_LINUX`, keeping its mypy cache
#: acceptance step off cold-cache megamac VMs. Unset, it is the light chain exactly.
QUALITY_RUNS_ON = (
    f"${{{{ fromJSON({MERGE_QUEUE_DISJUNCT} || vars.CI_RUNS_ON_QUALITY || "
    "vars.CI_RUNS_ON_LINUX || '\"ubuntu-latest\"') }}"
)
#: The `quality` route minus its merge-queue disjunct: what an unset
#: `CI_RUNS_ON_MERGE_QUEUE` resolves to.
PRE_ROUTE_QUALITY = (
    "${{ fromJSON(vars.CI_RUNS_ON_QUALITY || vars.CI_RUNS_ON_LINUX || '\"ubuntu-latest\"') }}"
)

_REPAIR_PR = (
    "(github.event_name == 'pull_request' && "
    "contains(github.event.pull_request.labels.*.name, 'ci:trunk-repair'))"
)
_MAIN_PUSH = "(github.event_name == 'push' && github.ref == 'refs/heads/main')"
#: The `test` shard job before this route: ADR-0041 reserve, then the trunk pool
#: (ADR-NEW-trunk-ci-runs-on-agentbox-hosts-only), then #2654's general chain.
PRE_ROUTE_SHARD_HEAD = (
    f"${{{{ fromJSON({_REPAIR_PR} && vars.CI_RUNS_ON_MAIN_FIX || "
    "((github.event_name == 'push' && github.ref == 'refs/heads/main') || "
    f"{_REPAIR_PR}) && vars.CI_RUNS_ON_TRUNK || "
)
SHARD_TAIL = (
    "vars.CI_RUNS_ON_PYTEST || vars.CI_RUNS_ON_E2E || "
    "vars.CI_RUNS_ON_LINUX || '\"ubuntu-latest\"') }}"
)
PRE_ROUTE_SHARD = PRE_ROUTE_SHARD_HEAD + SHARD_TAIL

#: e2e.yml's `gate` job before either e2e route, and still the `extended`
#: (nightly) job's route: the e2e pool, else hosted.
E2E_POOL_TAIL = "vars.CI_RUNS_ON_E2E || '\"ubuntu-latest\"') }}"
E2E_POOL_RUNS_ON = "${{ fromJSON(" + E2E_POOL_TAIL
#: The e2e trunk-repair reserve (ICE row INC-5,
#: ADR-NEW-e2e-trunk-repair-runner-reserve) in front of the e2e pool. Since Wed 4 Nov
#: 2026 (ADR-NEW-e2e-after-ci-gate) e2e.yml's pull-request runs are workflow_run
#: runs, whose payload carries no labels, so the guard reads the scope job's
#: `repair` output (it resolves the pull request's labels through the API) instead
#: of ADR-0041's `github.event.pull_request.labels` spelling on ci.yml's `test` job.
E2E_REPAIR_GUARD = "(needs.scope.outputs.repair == 'true')"
E2E_MAIN_FIX_DISJUNCT = f"{E2E_REPAIR_GUARD} && vars.CI_RUNS_ON_E2E_MAIN_FIX"
#: The `gate` job with the reserve alone: the control an unset
#: `CI_RUNS_ON_E2E_TRUNK` must resolve to for every event.
E2E_REPAIR_RESERVE_RUNS_ON = f"${{{{ fromJSON({E2E_MAIN_FIX_DISJUNCT} || {E2E_POOL_TAIL}"
#: The e2e trunk lane (ADR-NEW-main-e2e-gets-a-trunk-runner-lane, E2ELANE-01):
#: a push to main, and nothing else, prefers the `e2e-trunk` label. Repair PRs
#: are deliberately absent: they belong to the reserve above, as on ci.yml,
#: where CI_RUNS_ON_TRUNK and CI_RUNS_ON_MAIN_FIX are separate variables.
E2E_TRUNK_DISJUNCT = f"{_MAIN_PUSH} && vars.CI_RUNS_ON_E2E_TRUNK"
#: Repair routing stays first: the merge-queue preference sits after both repair
#: disjuncts and after the main-push one, and before the general chain.
SHARD_RUNS_ON = f"{PRE_ROUTE_SHARD_HEAD}{MERGE_QUEUE_DISJUNCT} || {SHARD_TAIL}"


#: e2e.yml's `gate` (amendment Fri 9 Oct 2026): a Trunk draft prefers its own e2e reserve,
#: `CI_RUNS_ON_E2E_MERGE_QUEUE`, never the pytest-host `CI_RUNS_ON_MERGE_QUEUE`. It requires
#: `CI_RUNS_ON_E2E` too, so the gate's hosted-only steps (`vars.CI_RUNS_ON_E2E == ''`) can
#: never run on the reserve, and the reserve can never be chosen while the gate is hosted.
E2E_MERGE_QUEUE_DISJUNCT = (
    f"{TRUNK_DRAFT_GUARD} && vars.CI_RUNS_ON_E2E && vars.CI_RUNS_ON_E2E_MERGE_QUEUE"
)
#: The `gate` before the merge-queue route: trunk lane, then repair reserve, then the pool.
PRE_ROUTE_E2E_GATE = f"${{{{ fromJSON({E2E_TRUNK_DISJUNCT} || {E2E_MAIN_FIX_DISJUNCT} || {E2E_POOL_TAIL}"
#: The stacked route: as above, with the merge-queue reserve after both disjuncts and before the pool.
E2E_GATE_RUNS_ON = (
    f"${{{{ fromJSON({E2E_TRUNK_DISJUNCT} || {E2E_MAIN_FIX_DISJUNCT} || "
    f"{E2E_MERGE_QUEUE_DISJUNCT} || {E2E_POOL_TAIL}"
)
#: e2e.yml's `root` job (issue #17178): the gate's route behind its own opt-in preference.
E2E_ROOT_DISJUNCT = "vars.CI_RUNS_ON_E2E && vars.CI_RUNS_ON_E2E_ROOT"
E2E_ROOT_RUNS_ON = E2E_GATE_RUNS_ON.replace("fromJSON(", f"fromJSON({E2E_ROOT_DISJUNCT} || ", 1)


#: The main-push reserve (Mon 2 Nov 2026): a push to main prefers the opt-in
#: `CI_RUNS_ON_MAIN` pool on the jobs main's verdict waits on (scope, test,
#: ci-gate; the Trunk quarantine pair sat there until Wed 4 Nov 2026), so main's verdict stops
#: queueing behind PR load. It sits FIRST, ahead of every other route. Unset, it is
#: falsy and each route resolves exactly as before. ci-insights joined them the same
#: day: it starts after `ci gate`, and the main-push concurrency group holds the next
#: main run pending until it completes (11 min seat wait on run 41530505387).
#: Wed 4 Nov 2026: contracts, frontend-build, frontend and quality joined too. They
#: hold the RUN's conclusion (the checkpoint verdict reads it), and on run
#: 41769345830 quality sat queued 26 min on the light pool while main-only seats
#: were idle.
MAIN_RESERVE_DISJUNCT = f"{_MAIN_PUSH} && vars.CI_RUNS_ON_MAIN"
_ROUTE_HEAD = "${{ fromJSON("


def with_main_reserve(runs_on: str) -> str:
    """`runs_on` with the main-push reserve in front of its whole chain."""
    assert runs_on.startswith(_ROUTE_HEAD), runs_on
    return f"{_ROUTE_HEAD}{MAIN_RESERVE_DISJUNCT} || {runs_on[len(_ROUTE_HEAD) :]}"


def without_main_reserve(runs_on: str) -> str:
    """`runs_on` with the one main-push reserve removed: the route before it."""
    return runs_on.replace(f"{MAIN_RESERVE_DISJUNCT} || ", "", 1)


#: The repair reserve on every ci.yml job (Wed 4 Nov 2026,
#: ADR-NEW-repair-pr-every-job-on-main-fix-seats): a pull_request labelled
#: `ci:trunk-repair` prefers the opt-in `CI_RUNS_ON_MAIN_FIX` seats on EVERY job, not
#: only the `test` shards (ADR-0041). It sits right after the main-push reserve where a
#: job has one, else first. Why: repair #8531 waited on `ci scope` on the light pool
#: from 06:40Z while the main-fix seats (agentbox-14/15, nucbox-wsl, nucbox-wsl-2)
#: were idle; 108 runs queued in 6 h and both workflows start on that pool. Unset,
#: the disjunct is falsy and every route resolves exactly as before.
MAIN_FIX_DISJUNCT = f"{_REPAIR_PR} && vars.CI_RUNS_ON_MAIN_FIX"


def with_main_fix(runs_on: str) -> str:
    """`runs_on` with the repair reserve second (after the main-push reserve) or first."""
    assert runs_on.startswith(_ROUTE_HEAD), runs_on
    assert "vars.CI_RUNS_ON_MAIN_FIX" not in runs_on, runs_on
    reserve_head = f"{_ROUTE_HEAD}{MAIN_RESERVE_DISJUNCT} || "
    head = reserve_head if runs_on.startswith(reserve_head) else _ROUTE_HEAD
    return f"{head}{MAIN_FIX_DISJUNCT} || {runs_on[len(head) :]}"


def without_main_fix(runs_on: str) -> str:
    """`runs_on` with the one repair reserve removed: the route before it."""
    return runs_on.replace(f"{MAIN_FIX_DISJUNCT} || ", "", 1)


#: The `fast` tier legs before the repair reserve: a `ci:trunk-repair` PR preferred
#: CI_RUNS_ON_TRUNK (ADR-NEW-trunk-ci-runs-on-agentbox-hosts-only), then the fast pool.
PRE_ROUTE_FAST = (
    f"${{{{ fromJSON({_REPAIR_PR} && vars.CI_RUNS_ON_TRUNK || "
    "vars.CI_RUNS_ON_FAST || vars.CI_RUNS_ON_PYTEST || vars.CI_RUNS_ON_E2E || "
    "vars.CI_RUNS_ON_LINUX || '\"ubuntu-latest\"') }}"
)
#: Wed 4 Nov 2026: the main-fix seats win on a repair PR; CI_RUNS_ON_TRUNK is its fallback.
FAST_RUNS_ON = with_main_fix(PRE_ROUTE_FAST)

#: The lander train reserve (Mon 16 Nov 2026, ADR-NEW-lander-train-ci-priority): a lander
#: bundle train prefers the opt-in `CI_RUNS_ON_TRAIN` pool on every ci.yml job that
#: carries the merge-queue route, right after that route. A train is identified by all
#: four facts, never its branch name alone (any PR author controls a branch name): the
#: event is a pull_request, the head is `lander-train/*`, the head lives in this
#: repository, and the author is the lander's GitHub App (REST login
#: `opendj-devops-trunk-merge[bot]`, the same guard ci.yml's charge step reads). Train
#: #15420 sat queued 20 min behind about 213 PR runs while 11 landable PRs waited on it.
#: Unset, the disjunct is falsy and every route resolves exactly as before.
LANDER_APP_LOGIN = "opendj-devops-trunk-merge[bot]"
TRAIN_GUARD = (
    "(github.event_name == 'pull_request' && "
    "startsWith(github.head_ref, 'lander-train/') && "
    "github.event.pull_request.head.repo.full_name == github.repository && "
    f"github.event.pull_request.user.login == '{LANDER_APP_LOGIN}')"
)
TRAIN_DISJUNCT = f"{TRAIN_GUARD} && vars.CI_RUNS_ON_TRAIN"


def with_train(runs_on: str) -> str:
    """`runs_on` with the train reserve right after its one merge-queue disjunct."""
    anchor = f"{MERGE_QUEUE_DISJUNCT} || "
    assert runs_on.count(anchor) == 1, runs_on
    assert "vars.CI_RUNS_ON_TRAIN" not in runs_on, runs_on
    return runs_on.replace(anchor, f"{anchor}{TRAIN_DISJUNCT} || ", 1)


def without_train(runs_on: str) -> str:
    """`runs_on` with the one train reserve removed: the route before it."""
    return runs_on.replace(f"{TRAIN_DISJUNCT} || ", "", 1)


#: MAIN_* routes: the main-push reserve first, the repair reserve second (SHARD_RUNS_ON
#: already carries the repair reserve first, so only the main-push one is added there),
#: and the train reserve right after the merge-queue route (Mon 16 Nov 2026).
MAIN_LIGHT_RUNS_ON = with_train(with_main_fix(with_main_reserve(LIGHT_RUNS_ON)))
MAIN_GATE_RUNS_ON = with_train(with_main_fix(with_main_reserve(GATE_RUNS_ON)))
MAIN_HEAVY_RUNS_ON = with_train(with_main_fix(with_main_reserve(HEAVY_RUNS_ON)))
MAIN_TOKEN_RUNS_ON = with_train(with_main_fix(with_main_reserve(TOKEN_RUNS_ON)))
#: The nightly pool (Mon 7 Dec 2026): the nightly, a `schedule` run or a `tier: nightly`
#: dispatch, prefers CI_RUNS_ON_FULL (the `ci-fast` seats) on the `test` shard job only,
#: ahead of every other route; loaded hosts outran wall-clock waits in its FULL shards.
NIGHTLY_GUARD = (
    "(github.event_name == 'schedule' || "
    "(github.event_name == 'workflow_dispatch' && inputs.tier == 'nightly'))"
)
NIGHTLY_DISJUNCT = f"{NIGHTLY_GUARD} && vars.CI_RUNS_ON_FULL"


def with_nightly_pool(runs_on: str) -> str:
    """`runs_on` with the nightly pool in front of its whole chain."""
    assert runs_on.startswith(_ROUTE_HEAD), runs_on
    return f"{_ROUTE_HEAD}{NIGHTLY_DISJUNCT} || {runs_on[len(_ROUTE_HEAD) :]}"


def without_nightly_pool(runs_on: str) -> str:
    """`runs_on` with the nightly pool removed: the route before it."""
    return runs_on.replace(f"{NIGHTLY_DISJUNCT} || ", "", 1)


MAIN_SHARD_RUNS_ON = with_nightly_pool(with_train(with_main_reserve(SHARD_RUNS_ON)))
MAIN_QUALITY_RUNS_ON = with_train(with_main_fix(with_main_reserve(QUALITY_RUNS_ON)))
#: The ci.yml jobs that carry the main-push reserve, and the exact route each carries.
MAIN_RESERVED_JOBS = {
    "scope": MAIN_GATE_RUNS_ON,
    "test": MAIN_SHARD_RUNS_ON,
    "ci-gate": MAIN_GATE_RUNS_ON,
    "ci-insights": MAIN_TOKEN_RUNS_ON,
    "contracts": MAIN_LIGHT_RUNS_ON,
    "frontend-build": MAIN_HEAVY_RUNS_ON,
    "frontend": MAIN_HEAVY_RUNS_ON,
    "quality": MAIN_QUALITY_RUNS_ON,
    # Wed 4 Nov 2026 (ADR-NEW-import-contracts-gate-on-pull-requests): the ci gate's route.
    "import-contracts": MAIN_GATE_RUNS_ON,
    # Sun 8 Nov 2026 (ADR-NEW-audio-rust-tests-on-pull-requests): the contracts job's route.
    "audio-rust": MAIN_LIGHT_RUNS_ON,
    # Mon 9 Nov 2026 (REQS-ONLY-CARRY, #10542): the scoped reqs checks a carried reqs-only
    # lander resolve runs instead of the full CI; the ci gate's light route.
    "reqs-carry": MAIN_LIGHT_RUNS_ON,
    # Thu 5 Nov 2026 (ADR-NEW-bundle-budget-pr-delta): the nightly rebaseline issue job.
    "bundle-rebaseline-issue": MAIN_LIGHT_RUNS_ON,
}
#: Every ci.yml job and the exact route it carries since the repair reserve widened to all.
REPAIR_ROUTED_JOBS = MAIN_RESERVED_JOBS | {"fast": FAST_RUNS_ON}




def without_merge_queue_route(runs_on: str) -> str:
    """`runs_on` with the one merge-queue disjunct removed: the pre-route expression."""
    return runs_on.replace(f"{MERGE_QUEUE_DISJUNCT} || ", "", 1)


#: runner-canary.yml's shard job (ADR-NEW-runner-canary): the budget gate's label map
#: indexed by the matrix vendor, and the matrix vendor list the gate allowed. No fallback
#: disjunct on purpose: a vendor the gate did not allow has no runner, never another one.
#: Every value the label map can hold is a vendor label from ci/runner-canary.json.
CANARY_RUNS_ON = "${{ fromJSON(needs.budget-gate.outputs.labels)[matrix.vendor] }}"
CANARY_VENDOR_MATRIX = "${{ fromJSON(needs.budget-gate.outputs.vendors) }}"
