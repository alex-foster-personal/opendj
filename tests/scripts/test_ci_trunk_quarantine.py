"""The Trunk quarantine verdict script and the e2e list client, both failing closed.

ADR-NEW-trunk-flaky-quarantine-on (the maintainer, Wed 30 Sep 2026): "Set TRUNK
QUARANTINE to True so flakey tests stop blocking merges so aggressively."
Since Wed 4 Nov 2026 (ADR-NEW-trunk-removed-from-pr-ci) ci.yml no longer runs
the quarantine jobs or the verdict script: its fast lane and cargo verdicts
are the plain exit code (tests/scripts/test_ci_fast_lane_verdict.py). e2e.yml
still runs the pair until its own removal, so the script and the list client
keep these tests.

  - [if] a shard fails only on tests Trunk quarantines [then] it passes while every other red still fails, [else stop]

Regression lines:
  - if an unlisted failure passes then quarantine is hiding a real regression
  - if a failure whose every failed test is listed still fails then quarantine does nothing
  - if exit 2, 4, 124 or 137 passes with listed failures then a collection error, a floor
    gate or a timeout is being excused as a flake
  - if an unreachable Trunk API yields a usable list then an outage quarantines by accident
  - if an unknown collection id yields an empty list then a typo reads as "nothing quarantined"
  - if an empty, not-ok or oversized list excuses anything then the fail-closed contract is gone
  - if exit 1 with no failed testcase passes then an unexplained red reads green
  - if the client calls /v2/test-cases then GB-26's 404 returns and excuses nothing
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

from scripts.ci_trunk_quarantine_verdict import NEVER_EXCUSED

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E = REPO_ROOT / ".github" / "workflows" / "e2e.yml"
VERDICT_SCRIPT = REPO_ROOT / "scripts" / "ci_trunk_quarantine_verdict.py"
LIST_JOB = "trunk-quarantine-list"

pytestmark = pytest.mark.requirement("CIQUAR-01")

FLAKY = ("tests.webui.test_queue", "test_flaky_one")
REAL = ("tests.webui.test_queue", "test_real_regression")


# -----------------------------------------------------------------------------
def _junit(tmp_path: Path, cases: list[tuple[str, str, str]]) -> Path:
    body = []
    for classname, name, kind in cases:
        inner = "" if kind == "pass" else f'<{kind} message="boom">trace</{kind}>'
        body.append(f'<testcase classname="{classname}" name="{name}" time="0.1">{inner}</testcase>')
    path = tmp_path / "junit-shard-1.xml"
    path.write_text(
        f'<?xml version="1.0"?><testsuites><testsuite name="pytest">{"".join(body)}</testsuite></testsuites>'
    )
    return path


def _listed(*keys: tuple[str, str], status: str = "ok") -> str:
    tests = ",".join(f'{{"c": "{c}", "n": "{n}"}}' for c, n in keys)
    return f'{{"status": "{status}", "tests": [{tests}]}}'


def _verdict(rc: str, quarantine: str, junit: Path) -> tuple[int, str]:
    done = subprocess.run(
        [
            sys.executable,
            str(VERDICT_SCRIPT),
            "--pytest-rc",
            rc,
            "--junit",
            str(junit),
            "--shard",
            "1",
        ],
        env={"PATH": os.environ.get("PATH", ""), "TRUNK_QUARANTINE_LIST": quarantine},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


# ----- the verdict script ----------------------------------------------------
def test_an_unlisted_failure_fails_the_shard(tmp_path: Path) -> None:
    junit = _junit(tmp_path, [(*FLAKY, "failure"), (*REAL, "failure"), ("tests.x", "test_ok", "pass")])
    rc, out = _verdict("1", _listed(FLAKY), junit)
    assert rc == 1 and "test_real_regression" in out and "VERDICT: FAIL" in out, out
    rc, out = _verdict("1", _listed(), junit)
    assert rc == 1, "empty list must excuse nothing: " + out


def test_a_listed_only_failure_passes_the_shard(tmp_path: Path) -> None:
    junit = _junit(tmp_path, [(*FLAKY, "failure"), (*REAL, "error"), ("tests.x", "test_ok", "pass")])
    rc, out = _verdict("1", _listed(FLAKY, REAL), junit)
    assert rc == 0 and "VERDICT: PASS" in out and "::warning title=Trunk quarantine excused 2" in out, out


def test_a_listed_drift_guard_failure_still_fails_the_shard(tmp_path: Path) -> None:
    """[if] Trunk quarantines a drift guard (it did on Tue 3 Nov 2026) [then] the next drift lands green, so fail."""
    guard = ("tests.scripts.test_ci_plan_carry_paths", "test_the_committed_path_list_is_exactly_the_derived_one")
    junit = _junit(tmp_path, [(*FLAKY, "failure"), (*guard, "failure")])
    rc, out = _verdict("1", _listed(FLAKY, guard), junit)
    assert rc == 1 and "VERDICT: FAIL" in out and "drift guard" in out and guard[1] in out, out


def test_every_never_excused_entry_names_a_test_that_exists() -> None:
    """[if] a drift guard is renamed or moved [then] its entry silently protects nothing, so fail."""
    assert NEVER_EXCUSED, "the never-excused set is empty"
    for classname, name in sorted(NEVER_EXCUSED):
        module = REPO_ROOT / (classname.replace(".", "/") + ".py")
        assert module.is_file(), f"{classname}: no file {module}"
        assert re.search(rf"^def {re.escape(name)}\(", module.read_text(), re.MULTILINE), (
            f"{classname} defines no {name}"
        )


def test_exit_zero_passes_without_any_list(tmp_path: Path) -> None:
    rc, out = _verdict("0", "", tmp_path / "absent.xml")
    assert rc == 0, out


@pytest.mark.parametrize("pytest_rc", ["2", "3", "4", "5", "124", "137", ""])
def test_any_exit_but_one_fails_even_when_every_failure_is_listed(tmp_path: Path, pytest_rc: str) -> None:
    junit = _junit(tmp_path, [(*FLAKY, "failure")])
    rc, out = _verdict(pytest_rc, _listed(FLAKY), junit)
    assert rc == 1 and "only exit 1 can be excused" in out, out
    assert _verdict("1", _listed(FLAKY), junit)[0] == 0, "control: the same report at exit 1 passes"


@pytest.mark.parametrize(
    "quarantine",
    [
        "",
        "not json",
        '{"status": "unreachable"}',
        '{"status": "ok"}',
        '["x"]',
        '{"status": "ok", "tests": [{"c": ""}]}',
    ],
)
def test_an_unusable_list_fails_closed(tmp_path: Path, quarantine: str) -> None:
    junit = _junit(tmp_path, [(*FLAKY, "failure")])
    rc, out = _verdict("1", quarantine, junit)
    assert rc == 1 and "nothing is quarantined" in out, out


def test_an_oversized_list_is_a_mass_false_flag(tmp_path: Path) -> None:
    junit = _junit(tmp_path, [(*FLAKY, "failure")])
    padding = [("tests.pad", f"test_{i}") for i in range(400)]
    rc, out = _verdict("1", _listed(FLAKY, *padding), junit)
    assert rc == 1 and "mass false flag" in out, out
    assert _verdict("1", _listed(FLAKY, *padding[:100]), junit)[0] == 0, "control: a plausible list passes"


def test_too_many_excused_failures_in_one_shard_is_an_infra_burst(tmp_path: Path) -> None:
    keys = [("tests.burst", f"test_{i}") for i in range(11)]
    junit = _junit(tmp_path, [(*k, "error") for k in keys])
    rc, out = _verdict("1", _listed(*keys), junit)
    assert rc == 1 and "infrastructure burst" in out, out
    junit = _junit(tmp_path, [(*k, "error") for k in keys[:10]])
    assert _verdict("1", _listed(*keys), junit)[0] == 0, "control: ten excused failures pass"


def test_exit_one_without_a_usable_report_fails(tmp_path: Path) -> None:
    rc, out = _verdict("1", _listed(FLAKY), tmp_path / "absent.xml")
    assert rc == 1 and "does not exist" in out, out
    (tmp_path / "bad.xml").write_text("<testsuites><testsuite>")
    assert _verdict("1", _listed(FLAKY), tmp_path / "bad.xml")[0] == 1
    rc, out = _verdict("1", _listed(FLAKY), _junit(tmp_path, [(*FLAKY, "pass")]))
    assert rc == 1 and "no failed testcase" in out, out


# ----- the e2e Python list client, driven by a real localhost HTTP server -----
@contextmanager
def _http_server(respond: Callable[[str], tuple[int, bytes]]) -> Iterator[tuple[str, list[str]]]:
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            status, body = respond(self.path)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", hits
    finally:
        server.shutdown()
        server.server_close()


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _json(payload: object) -> bytes:
    return json.dumps(payload).encode()


def _e2e_list_run() -> str:
    """The e2e list job's fetch step, as CI runs it: one copy, no module beside it."""
    workflow = yaml.safe_load(E2E.read_text())
    steps = workflow["jobs"][LIST_JOB]["steps"]
    return next(step for step in steps if step.get("id") == "fetch")["run"]


_HEREDOC_OPEN = (
    '# Resolved once, never a bare python3 in argv (AGENTS.md, "Portable by default").\n'
    'py="$(command -v python3)" || '
    '{ echo "::error title=Trunk quarantine list::no python3 on PATH"; exit 1; }\n'
    "\"$py\" -I -S <<'PY'\n"
)
_HEREDOC_CLOSE = "PY\n"


def _e2e_list_client() -> str:
    """The Python the run block feeds the resolved python3, byte for byte.

    The run block must be exactly one heredoc, so running its body with this
    interpreter is running the step. That keeps these tests portable: no bash
    and no python3 on PATH, which a Windows checkout has neither of."""
    run = _e2e_list_run()
    assert run.startswith(_HEREDOC_OPEN) and run.endswith("\n" + _HEREDOC_CLOSE), run[:80]
    body = run[len(_HEREDOC_OPEN) : -len(_HEREDOC_CLOSE)]
    assert "PY" not in body.splitlines(), "a PY line inside would end the heredoc early"
    return body


def _e2e_list_attempts() -> int:
    match = re.search(r"^\s*ATTEMPTS = (\d+)$", _e2e_list_client(), re.M)
    assert match, "the e2e list client no longer declares ATTEMPTS"
    return int(match.group(1))


def _run_list(
    tmp_path: Path,
    *,
    api_url: str,
    token: str = "tok",
    collection_id: str = "col",
    client_source: str | None = None,
) -> tuple[int, str, str]:
    output = tmp_path / "github_output"
    output.write_text("")
    env = {
        "PATH": os.environ.get("PATH", ""),
        "GITHUB_OUTPUT": str(output),
        "TRUNK_API_URL": api_url,
        "TRUNK_TEST_COLLECTION_ID": collection_id,
    }
    if token:
        env["TRUNK_API_TOKEN"] = token
    if "SYSTEMROOT" in os.environ:  # Windows sockets need it in a child's env
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    source = _e2e_list_client() if client_source is None else client_source
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", source],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return done.returncode, output.read_text(), done.stderr


def test_the_python_list_client_refuses_an_error_envelope(tmp_path: Path) -> None:
    def respond(path: str) -> tuple[int, bytes]:
        if path.startswith("/v2/test-collections/"):
            return 200, _json({"id": "col"})
        return 200, _json({"error": "nope"})

    with _http_server(respond) as (api_url, _hits):
        rc, written, _err = _run_list(tmp_path, api_url=api_url)
    assert rc != 0
    assert "list=" not in written


def test_the_python_list_client_refuses_a_collection_id_mismatch(tmp_path: Path) -> None:
    def respond(_path: str) -> tuple[int, bytes]:
        return 200, _json({"id": "other"})

    with _http_server(respond) as (api_url, hits):
        rc, written, _err = _run_list(tmp_path, api_url=api_url)
    assert rc != 0
    assert "list=" not in written
    assert not any(hit.startswith("/v2/tests") for hit in hits)


def test_the_python_list_client_refuses_a_missing_token(tmp_path: Path) -> None:
    rc, written, err = _run_list(tmp_path, api_url="http://127.0.0.1:9", token="")
    assert rc != 0
    assert "not provisioned" in err
    assert "list=" not in written


def test_the_python_list_client_fails_closed_on_an_unreachable_port(tmp_path: Path) -> None:
    rc, written, _err = _run_list(tmp_path, api_url=f"http://127.0.0.1:{_closed_port()}")
    assert rc != 0
    assert "list=" not in written


def test_the_python_list_client_fails_closed_on_a_persistent_500(tmp_path: Path) -> None:
    def respond(path: str) -> tuple[int, bytes]:
        if path.startswith("/v2/test-collections/"):
            return 200, _json({"id": "col"})
        return 500, b'{"error":"boom"}'

    with _http_server(respond) as (api_url, hits):
        rc, written, _err = _run_list(tmp_path, api_url=api_url)
    assert rc != 0
    assert "list=" not in written
    assert sum(1 for hit in hits if hit.startswith("/v2/tests")) == _e2e_list_attempts()


def test_the_python_list_client_fails_closed_on_http_404_for_the_collection(tmp_path: Path) -> None:
    """[if] Trunk rejects the collection id [then] the client exits nonzero and writes no list, [else stop]."""

    def respond(path: str) -> tuple[int, bytes]:
        if path.startswith("/v2/test-collections/"):
            return 404, b'{"error":"not found"}'
        raise AssertionError(f"unexpected path after collection 404: {path}")

    with _http_server(respond) as (api_url, hits):
        rc, written, err = _run_list(tmp_path, api_url=api_url)
    assert rc != 0
    assert "list=" not in written
    assert "HTTP 404" in err
    assert hits == [f"/v2/test-collections/col"]


def test_regression_gb26_test_cases_endpoint_fails_loudly_without_a_list(tmp_path: Path) -> None:
    """GB-26: GET /v2/test-cases answered HTTP 404 in ~3s; must not emit status=ok."""

    client = _e2e_list_client()
    assert 'TESTS_PATH = "/v2/tests"' in client, "control: the workflow client uses /v2/tests"
    mutated = client.replace('TESTS_PATH = "/v2/tests"', 'TESTS_PATH = "/v2/test-cases"', 1)
    assert 'TESTS_PATH = "/v2/test-cases"' in mutated

    def respond(path: str) -> tuple[int, bytes]:
        if path.startswith("/v2/test-collections/"):
            return 200, _json({"id": "col"})
        if path.startswith("/v2/test-cases"):
            return 404, b'{"error":"not found"}'
        raise AssertionError(f"unexpected path: {path}")

    with _http_server(respond) as (api_url, hits):
        rc, written, err = _run_list(tmp_path, api_url=api_url, client_source=mutated)
    assert rc != 0
    assert "list=" not in written
    assert "HTTP 404" in err
    assert any(hit.startswith("/v2/test-cases") for hit in hits)


# A localhost server can only prove refusals. A hand-authored success body
# (className/name rows, hasMore, nextCursor) cannot prove Trunk's real
# response or pagination contract, so success is read from the live API.
_LIVE_COLLECTION = "L3VoLxNK"


def test_the_python_list_client_reads_the_live_e2e_collection(tmp_path: Path) -> None:
    """[if] Trunk is reachable with a token [then] the live list parses, [else stop]."""
    token = os.environ.get("TRUNK_API_TOKEN", "")
    if not token:
        pytest.skip(
            "UNAVAILABLE: TRUNK_API_TOKEN is not set in this environment, so the live "
            "Trunk /v2/test-collections + /v2/tests success and pagination path cannot "
            "be exercised. No captured real Trunk exchange exists in tests/fixtures, and "
            "a hand-authored response would be simulated API success (Codex P1/BLOCKING, "
            "#5891, discussion_r4212440350)."
        )
    rc, written, _err = _run_list(
        tmp_path,
        api_url="https://api.trunk.io",
        token=token,
        collection_id=_LIVE_COLLECTION,
    )
    assert rc == 0, written
    line = written.strip()
    assert line.startswith("list="), line
    payload = json.loads(line.removeprefix("list="))
    assert payload["status"] == "ok"
    assert isinstance(payload["tests"], list)
    for row in payload["tests"]:
        assert set(row) == {"c", "n"}, row
        assert isinstance(row["c"], str) and row["c"], row
        assert isinstance(row["n"], str) and row["n"], row
