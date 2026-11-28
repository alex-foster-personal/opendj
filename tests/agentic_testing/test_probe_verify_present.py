"""probe.mjs must not report `ok` for a click whose declared effect never showed up (issue #3205).

[if] a click's verify.present target never becomes visible [then] outcome is error, [else stop].
[if] a click's verify.present target is satisfied [then] outcome stays ok, [else stop].
[if] a bare-text verify target appears AFTER the click [then] the probe waits and outcome is ok, [else stop].
[if] a bare-text verify target never appears [then] outcome is error, never unknown, [else stop].
[if] the probe cannot measure the verify target (selector syntax, closed page) [then] outcome is unknown, [else stop].
[if] a step carries verify.present [then] its screenshot is captured after the wait, [else stop].
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.requirement("AGT-26")

REPO = Path(__file__).resolve().parents[2]

# Mirrors deck-transport's step 2 (context-menu-load-deck-1) and its own declared Success
# condition (data-testid="unload-deck-1" present), from
# private-path-redacted.
# A FakeLocator stands in for Playwright: it lets the click's own target resolve and "click"
# cleanly (outcome would be `ok` under the pre-#3205 logic) while the verify target never
# becomes visible, reproducing exactly the gap the issue reports: a dispatched click recorded
# `ok` although the thing it was for never happened.
#
# The text fixtures reproduce PR #3259's review finding (P1): getByText counts 0 at the
# instant of the click and 1 from 150 ms later (a real render/network round trip), or 0
# forever. The pre-fix probe snapshotted text targets with count() and mapped both to
# `unknown`. The fake's waitFor polls, like Playwright's, up to the timeout it is given, and
# honors `.or()` composition by OR-ing its operands' presence.
_SCRIPT = """
import { handleAction } from "./ops/agentic_testing/probe.mjs";
import { mkdtemp, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const outDir = await mkdtemp(path.join(os.tmpdir(), "agt-verify-"));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Event log per fixture: the order of "click", "visible" and "screenshot" is the evidence
// that the screenshot is taken after the verify wait, not before it.
let log = [];
let clickedAt = null;
let visibleLogged = false;
let pageClosed = false;
function lateTextVisible() {
  const on = clickedAt !== null && Date.now() - clickedAt > 150;
  if (on && !visibleLogged) { visibleLogged = true; log.push("visible"); }
  return on;
}

const SYNTAX_ERROR_PREFIX = "[unclosed";
const CLOSED_PAGE_TEXT = "page goes away";

class FakeLocator {
  constructor(found, selector) { this.found = found; this.selector = selector; }
  isFound() { return typeof this.found === "function" ? this.found() : this.found; }
  first() { return this; }
  or(other) {
    return new FakeLocator(() => this.isFound() || other.isFound(), `${this.selector} | ${other.selector}`);
  }
  async count() { return this.isFound() ? 1 : 0; }
  async click() { log.push("click"); clickedAt = Date.now(); }
  async fill() {}
  async waitFor({ timeout } = {}) {
    if (this.selector.startsWith(SYNTAX_ERROR_PREFIX)) {
      throw new Error(`locator.waitFor: Unexpected token "[" while parsing css selector "${this.selector}". Did you mean to CSS.escape it?`);
    }
    if (this.selector.includes(CLOSED_PAGE_TEXT)) {
      pageClosed = true;
      throw new Error("locator.waitFor: Target page, context or browser has been closed");
    }
    const t0 = Date.now();
    while (Date.now() - t0 < timeout) {
      if (this.isFound()) return;
      await sleep(10);
    }
    // Shaped like Playwright's TimeoutError: the call log names the locator, target text included.
    const timeoutErr = new Error(
      `locator.waitFor: Timeout ${timeout}ms exceeded.\nCall log:\n  - waiting for ${this.selector} to be visible`,
    );
    timeoutErr.name = "TimeoutError";
    throw timeoutErr;
  }
}

const CLICK_TARGET = "[data-testid=context-menu-load-deck-1]";
const VERIFY_TARGET = "[data-testid=unload-deck-1]";
const LATE_TEXT = "Loaded";

const page = {
  getByLabel: (t) => new FakeLocator(false, `label=${t}`),
  getByRole: (role, opts) => new FakeLocator(false, `role=${role}[name=${opts?.name ?? ""}]`),
  getByText: (t) => new FakeLocator(t === LATE_TEXT ? lateTextVisible : false, `text=${t}`),
  locator: (sel) => new FakeLocator(sel === CLICK_TARGET, sel),
  // Like a real page: once closed, a screenshot throws the same closed error.
  screenshot: async ({ path: p }) => {
    if (pageClosed) throw new Error("page.screenshot: Target page, context or browser has been closed");
    log.push("screenshot");
    await writeFile(p, Buffer.alloc(0));
  },
};

const counter = { value: 1 };
async function run(id, verify) {
  log = []; clickedAt = null; visibleLogged = false; pageClosed = false;
  const req = { id, action: "click", target: CLICK_TARGET };
  if (verify !== undefined) req.verify = verify;
  const result = await handleAction(page, req, outDir, counter);
  return { ...result, log };
}

const contradicted = await run("1", { present: VERIFY_TARGET });
const satisfied = await run("2", { present: CLICK_TARGET });
const syntaxError = await run("3", { present: SYNTAX_ERROR_PREFIX });
const undeclared = await run("4");
const lateText = await run("5", { present: LATE_TEXT });
const neverText = await run("6", { present: "Track never loads" });
const closedPage = await run("7", { present: CLOSED_PAGE_TEXT });
const closedWordsInTarget = await run("8", { present: "Session has been closed" });

console.log(JSON.stringify({ contradicted, satisfied, syntaxError, undeclared, lateText, neverText, closedPage, closedWordsInTarget }));
"""


@pytest.fixture(scope="module")
def data() -> dict:
    # Two fixtures (contradicted, neverText) each spend the probe's full 5 s verify budget,
    # so the script runs once per module rather than once per test.
    result = subprocess.run(
        ["node", "--input-type=module", "-e", _SCRIPT],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(REPO),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip())


def test_click_that_dispatches_without_its_declared_effect_is_not_ok(data: dict) -> None:
    assert data["contradicted"]["outcome"] == "error"
    assert "unload-deck-1" in data["contradicted"]["error"]


def test_click_whose_declared_effect_actually_appears_stays_ok(data: dict) -> None:
    assert data["satisfied"]["outcome"] == "ok"


def test_text_that_appears_after_the_click_is_waited_for_and_ok(data: dict) -> None:
    # PR #3259 review P1, direction one: the pre-fix probe read this as `unknown`.
    assert data["lateText"]["outcome"] == "ok", data["lateText"]
    assert data["lateText"]["error"] is None


def test_text_that_never_appears_is_error_not_unknown(data: dict) -> None:
    # PR #3259 review P1, direction two: `unknown` here is the fail-open direction, because
    # queue_findings skips unverdicted rows and files no finding for the step that broke.
    assert data["neverText"]["outcome"] == "error", data["neverText"]
    assert "Track never loads" in data["neverText"]["error"]


def test_selector_syntax_error_is_unknown_not_a_verdict(data: dict) -> None:
    assert data["syntaxError"]["outcome"] == "unknown", data["syntaxError"]
    assert "could not be measured" in data["syntaxError"]["error"]


def test_closed_page_under_the_wait_is_unknown_not_a_verdict(data: dict) -> None:
    # The post-wait screenshot also throws on the closed page; the row must stay unknown.
    assert data["closedPage"]["outcome"] == "unknown", data["closedPage"]
    assert "could not be measured" in data["closedPage"]["error"], data["closedPage"]
    assert data["closedPage"]["screenshot"] is None


def test_a_timeout_whose_target_names_closed_words_is_a_verdict(data: dict) -> None:
    assert data["closedWordsInTarget"]["outcome"] == "error", data["closedWordsInTarget"]


def test_click_without_a_declared_verify_target_is_unchanged(data: dict) -> None:
    assert data["undeclared"]["outcome"] == "ok"
    assert data["undeclared"]["log"] == ["click", "screenshot"]


def test_screenshot_is_captured_after_the_verify_wait(data: dict) -> None:
    # PR #3259 review P3: the row's evidence must show the state that produced the verdict.
    assert data["lateText"]["log"] == ["click", "visible", "screenshot"], data["lateText"]["log"]
    assert data["lateText"]["screenshot"] is not None
    # An error row still gets its (post-wait) screenshot.
    assert data["neverText"]["log"] == ["click", "screenshot"]
    assert data["neverText"]["screenshot"] is not None
