/**
 * Pin lifecycle read side (issue #858): status, unread marker, archive,
 * follow-on.
 *
 * The write side (PATCH status/issue_url/agent_note) landed in #873. This
 * covers what the widget DOES with those fields, and it lives in pure logic
 * for the same reason feedback.ts already does: node:test can drive it with
 * plain objects, no DOM and no Svelte runtime.
 *
 * Regression lines:
 * - if a pin written before the lifecycle (status null) stops reading as open
 *   then 22 of the maintainer's 35 live pins vanish or render as an unknown state
 * - if an unrecognised status string is trusted then a typo'd PATCH paints a
 *   pin an undefined colour instead of failing back to open
 * - if an archived pin is still drawn then archive does nothing on screen
 * - if a pin with no updated_at reads as unread then every pin an agent never
 *   touched wears a blue dot and the marker means nothing
 * - if seen state is compared by anything but the stamp then a SECOND agent
 *   update after a read leaves no dot and the maintainer never sees the reply
 * - if localStorage junk crashes parsePinSeen then the widget dies on mount
 * - if markSeen drops the other pins' stamps then reading one pin marks the
 *   whole board read
 * - if follow-on text stops naming the parent then the new pin is an orphan
 * - if Archive/Follow-on offer themselves on an open or issued pin then the maintainer
 *   is invited to archive work that is not done
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { before, test } from "node:test";
import { fileURLToPath } from "node:url";

import { loadTypeScriptModule } from "./load-typescript.mjs";

let fb;
let partial;
before(async () => {
  fb = await loadTypeScriptModule("src/lib/rb/feedback.ts");
  partial = await loadTypeScriptModule("src/lib/rb/feedback-pin-partial.ts");
});

const pin = (over = {}) => ({
  id: "abc123",
  x_pct: 10,
  y_pct: 20,
  anchor: ".bank",
  page: "/performance",
  text: "hot cues ignore BSM",
  created_at: "2026-09-02T09:01:16Z",
  status: null,
  issue_url: null,
  agent_note: null,
  updated_at: null,
  ...over,
});

const MARKERS = readFileSync(
  new URL('../../src/lib/components/rb/feedback/FeedbackPinMarkers.svelte', import.meta.url),
  'utf8',
);

test('agent pins use the robot glyph, purple active identity, and green resolved lifecycle states', () => {
  assert.match(MARKERS, /class:fb-agent=\{pin\.author === 'agent'\}/);
  assert.match(MARKERS, /fb-robot/);
  assert.match(MARKERS, /#a855f7/);
  assert.match(MARKERS, /\.fb-agent\.fb-merged \{ color: var\(--rb-green\); \}/);
});

// ----- pinStatus ----------------------------------------------------------
test("a pin with no status reads as open, not as an unknown state", () => {
  assert.equal(fb.pinStatus(pin()), "open");
  assert.equal(fb.pinStatus(pin({ status: undefined })), "open");
});

test("a blocked note separates the maintainer's actionable first sentence from its detail", () => {
	const note = "auth: the maintainer must provide the Rekordbox login approval. The import cannot continue without it.";
	assert.equal(fb.blockedPinRequest(note), "auth: the maintainer must provide the Rekordbox login approval.");
  assert.equal(fb.blockedPinDetail(note), "The import cannot continue without it.");
	const leadingNote = "  auth: the maintainer must provide the Rekordbox login approval. The import cannot continue without it.";
	assert.equal(fb.blockedPinRequest(leadingNote), "auth: the maintainer must provide the Rekordbox login approval.");
	assert.equal(fb.blockedPinDetail(leadingNote), "The import cannot continue without it.");
});

test("each lifecycle status round-trips", () => {
  for (const status of ["open", "issued", "blocked", "fixed", "merged", "harvested", "archived"]) {
    assert.equal(fb.pinStatus(pin({ status })), status);
  }
});

test("an unrecognised status falls back to open rather than being trusted", () => {
  assert.equal(fb.pinStatus(pin({ status: "done" })), "open");
  assert.equal(fb.pinStatus(pin({ status: "" })), "open");
});

test("the main comment hover summary counts actual active lifecycle states", () => {
  assert.deepEqual(
    fb.summarizePinStatuses([
      pin({ id: "untriaged", status: null }),
      pin({ id: "open", status: "open" }),
      pin({ id: "issued", status: "issued" }),
      pin({ id: "blocked", status: "blocked" }),
      pin({ id: "fixed", status: "fixed" }),
      pin({ id: "merged", status: "merged" }),
      pin({ id: "harvested", status: "harvested" }),
      pin({ id: "archived", status: "archived" }),
    ]),
    { total: 7, untriaged: 1, open: 1, issued: 1, blocked: 1, fixed: 1, merged: 1, harvested: 1 },
  );
  assert.equal(
    fb.describePinStatusSummary([pin({ id: "open", status: "open" })]),
    "Active comment pins: 1 total - 0 untriaged, 1 open, 0 issued, 0 blocked, 0 fixed, 0 merged, 0 harvested",
  );
});

// ----- what is drawn ------------------------------------------------------
test("archived pins are not drawn; every other status is", () => {
  assert.equal(fb.isPinDrawn(pin({ status: "archived" })), false);
  for (const status of [null, "open", "issued", "blocked", "fixed", "merged"]) {
    assert.equal(fb.isPinDrawn(pin({ status })), true, `status=${status}`);
  }
});

// ----- partial state (pin 58a16ac781db, follow-on to #907) ---------------
/**
 * A pin can be genuinely PART fixed - some of the defect addressed, some
 * work still open - and pinStatus() has no way to say that: it is only
 * ever open/issued/fixed/merged/archived. Adding a real "partial" status
 * value would mean the daemon's PATCH schema (feedback_pins.py
 * _PATCHABLE_STATUSES) accepting a new persisted enum member, which is a
 * daemon-side schema change, not a frontend one - out of scope for this
 * pin (see the PR body for the (A)/(B) sizing call).
 *
 * Instead this is derived PURELY from two fields the daemon already
 * persists for every pin: `status` and `agent_note` (the one free-text
 * reply field, #873). The convention: a reply that starts with the literal
 * prefix "PARTIAL:" (case-insensitive) and names where the remaining work
 * went (a "#123" issue/PR reference or an http(s) URL) marks the pin
 * partially fixed. No new status value, no daemon change, no migration.
 */
test("a bare agent_note is never read as partial", () => {
  assert.equal(partial.isPartialNote(null), false);
  assert.equal(partial.isPartialNote(undefined), false);
  assert.equal(partial.isPartialNote(""), false);
  assert.equal(partial.isPartialNote("fixed the easy half"), false);
});

test("the PARTIAL: prefix alone is not enough - it must say where the rest went", () => {
  assert.equal(
    partial.isPartialNote("PARTIAL: fixed the waveform marker, more to do"),
    false,
    "no issue/PR/URL reference named",
  );
});

test("PARTIAL: plus an issue/PR reference or a URL reads as a partial note", () => {
  assert.equal(partial.isPartialNote("PARTIAL: markers fixed, remainder in #1150"), true);
  assert.equal(partial.isPartialNote("partial: see https://github.com/x/y/pull/42"), true);
  assert.equal(
    partial.isPartialNote("  PARTIAL: leading/trailing space, remainder in #12  "),
    true,
  );
});

test("a mid-sentence PARTIAL is not the convention - it must lead the reply", () => {
  assert.equal(partial.isPartialNote("this is only PARTIAL: see #12"), false);
});

test("pinVisualState renders partial only for an open/issued pin with a partial note", () => {
  const note = "PARTIAL: half fixed, remainder in #1150";
  assert.equal(partial.pinVisualState(pin({ status: null, agent_note: note })), "partial");
  assert.equal(partial.pinVisualState(pin({ status: "open", agent_note: note })), "partial");
  assert.equal(partial.pinVisualState(pin({ status: "issued", agent_note: note })), "partial");
});

test("pinVisualState never downgrades a resolved or archived pin to partial", () => {
  const note = "PARTIAL: half fixed, remainder in #1150";
  for (const status of ["fixed", "merged", "archived"]) {
    assert.equal(
      partial.pinVisualState(pin({ status, agent_note: note })),
      status,
      `a ${status} pin must keep showing as ${status}, never regress to partial`,
    );
  }
});

test("pinVisualState falls through to the plain status when the note is not partial", () => {
  for (const status of [null, "open", "issued", "fixed", "merged", "archived"]) {
    assert.equal(
      partial.pinVisualState(pin({ status, agent_note: "just a normal reply" })),
      fb.pinStatus(pin({ status })),
      `status=${status}`,
    );
  }
});

// ----- archive / follow-on gating ----------------------------------------
test("Archive and Follow-on offer themselves on fixed and merged pins only", () => {
  for (const status of ["fixed", "merged"]) {
    assert.equal(fb.pinIsDone(pin({ status })), true, `status=${status}`);
  }
  for (const status of [null, "open", "issued", "archived"]) {
    assert.equal(
      fb.pinIsDone(pin({ status })),
      false,
      `an unfinished pin must not invite an archive: status=${status}`,
    );
  }
});

// ----- follow-on text -----------------------------------------------------
test("follow-on text names the parent issue when there is one", () => {
  assert.equal(
    fb.followOnText(
      pin({
        issue_url: "https://github.com/maintainer/music-dj-tools/issues/888",
      }),
    ),
    "Follow-on to https://github.com/maintainer/music-dj-tools/issues/888: ",
  );
});

test("follow-on text falls back to the parent pin id when no issue was filed", () => {
  // 13 of the maintainer's live pins are fixed with no issue_url: the follow-on must
  // still point somewhere real.
  assert.equal(fb.followOnText(pin({ id: "b44c957f082f" })), "Follow-on to b44c957f082f: ");
});

// ----- pin body placement -------------------------------------------------
test("a pin near the right edge opens its body INSIDE the viewport", () => {
  // the maintainer has a live pin at 98.48% - without the clamp its Archive and
  // Follow-on buttons open past the edge and cannot be pressed.
  const style = fb.pinBodyStyle({ x_pct: 98.48, y_pct: 2.23 });
  assert.match(style, /left:min\(98\.48%, max\(0px, calc\(100vw - \d+px\)\)\)/);
  assert.match(style, /top:min\(2\.23%, max\(0px, calc\(100vh - \d+px\)\)\)/);
});

test("the pin body clamp floors at 0px so an undersized viewport does not go negative", () => {
  // Below a 252px-wide or 320px-tall viewport the calc() alone goes negative
  // and min() would place the body off-screen; max(0px, ...) floors it.
  const style = fb.pinBodyStyle({ x_pct: 50, y_pct: 50 });
  assert.match(style, /left:min\(50%, max\(0px, calc\(100vw - 252px\)\)\)/);
  assert.match(style, /top:min\(50%, max\(0px, calc\(100vh - 320px\)\)\)/);
});

test("the vertical clamp reserves the body's FULL max-height, not a guess", () => {
  // .fb-pin-body caps at max-height: 320px, and box-sizing: border-box means
  // padding is already inside that number. A clamp smaller than 320px still
  // lets a pin with a long agent note push Archive/Follow-on/Close below the
  // fold - the exact bug this guard exists to catch.
  const style = fb.pinBodyStyle({ x_pct: 50, y_pct: 90 });
  assert.match(style, /top:min\(90%, max\(0px, calc\(100vh - 320px\)\)\)/);
});

// ----- the unread marker (the maintainer, Wed 2 Sep 2026 17:12) --------------------
test("a pin no agent has touched is never unread", () => {
  assert.equal(fb.isPinUnread(pin(), {}), false);
  assert.equal(fb.isPinUnread(pin({ updated_at: null }), { abc123: "x" }), false);
});

test("an agent update with no seen stamp at all is unread", () => {
  assert.equal(fb.isPinUnread(pin({ updated_at: "2026-09-02T14:37:45Z" }), {}), true);
});

test("a seen stamp older than the update is unread; equal or newer is read", () => {
  const p = pin({ updated_at: "2026-09-02T14:37:45Z" });
  assert.equal(fb.isPinUnread(p, { abc123: "2026-09-02T14:32:04Z" }), true);
  assert.equal(fb.isPinUnread(p, { abc123: "2026-09-02T14:37:45Z" }), false);
  assert.equal(fb.isPinUnread(p, { abc123: "2026-09-02T15:00:00Z" }), false);
});

test("a second agent update after a read re-raises the dot", () => {
  // The whole point of storing the STAMP rather than a read boolean.
  const seen = fb.markPinSeen({}, pin({ updated_at: "2026-09-02T14:32:04Z" }));
  assert.equal(fb.isPinUnread(pin({ updated_at: "2026-09-02T14:32:04Z" }), seen), false);
  assert.equal(fb.isPinUnread(pin({ updated_at: "2026-09-02T14:37:45Z" }), seen), true);
});

test("marking one pin seen leaves every other pin's stamp intact", () => {
  const seen = fb.markPinSeen(
    { other: "2026-09-01T00:00:00Z" },
    pin({ updated_at: "2026-09-02T14:37:45Z" }),
  );
  assert.deepEqual(seen, {
    other: "2026-09-01T00:00:00Z",
    abc123: "2026-09-02T14:37:45Z",
  });
});

test("marking an untouched pin seen stores nothing, so the map cannot grow forever", () => {
  assert.deepEqual(fb.markPinSeen({}, pin({ updated_at: null })), {});
});

// ----- the seen codec -----------------------------------------------------
test("the seen map round-trips through its localStorage codec", () => {
  const seen = { abc123: "2026-09-02T14:37:45Z" };
  assert.deepEqual(fb.parsePinSeen(fb.serializePinSeen(seen)), seen);
});

test("no stored value, junk, or a wrong shape reads as an empty map, never a crash", () => {
  for (const raw of [null, "", "not json", "[1,2]", '"str"', "12", "null"]) {
    assert.deepEqual(fb.parsePinSeen(raw), {}, `raw=${raw}`);
  }
});

test("non-string stamps inside a stored map are dropped, not carried", () => {
  assert.deepEqual(fb.parsePinSeen('{"a":"2026-09-02T14:37:45Z","b":7,"c":null}'), {
    a: "2026-09-02T14:37:45Z",
  });
});

test("the storage key is the one agreed key, versioned", () => {
  assert.equal(fb.PIN_SEEN_KEY, "mdt.feedback.pinSeen.v1");
});

// ----- the wiring, which no pure-logic test can see -----------------------
/**
 * The helpers above are inert unless FeedbackWidget actually consults them.
 * Reverting only the component would leave every test above green while the
 * pins stayed amber, so guard the wiring in the source the same way
 * feedback-logic.test.mjs guards the panel drag and FB-07 guards the cluster.
 */
const WIDGET = readFileSync(
  fileURLToPath(new URL("../../src/lib/components/rb/FeedbackWidget.svelte", import.meta.url)),
  "utf8",
);
const PIN_LAYER = readFileSync(
  fileURLToPath(new URL("../../src/lib/components/rb/FeedbackPinLayer.svelte", import.meta.url)),
  "utf8",
);
const PIN_CARD = readFileSync(
  fileURLToPath(new URL("../../src/lib/components/rb/FeedbackPinCard.svelte", import.meta.url)),
  "utf8",
);
// The marker layer moved out of FeedbackWidget into its own component; the
// guards below follow the markup rather than the filename, so they still fail
// if the status class or its palette is reverted.
const PIN_MARKERS = readFileSync(
  fileURLToPath(
    new URL("../../src/lib/components/rb/feedback/FeedbackPinMarkers.svelte", import.meta.url),
  ),
  "utf8",
);
// savePinDraft/focusPinDraftTextarea moved out into their own component
// (Thu 3 Sep 2026, pin review v2) for the same file-size reason PIN_CARD and
// PIN_MARKERS did; the guards below follow the code, not the filename.
const DRAFT_BUBBLE = readFileSync(
  fileURLToPath(
    new URL("../../src/lib/components/rb/FeedbackPinDraftBubble.svelte", import.meta.url),
  ),
  "utf8",
);

test("wiring: the pin layer filters archived pins out of what it draws", () => {
  assert.match(PIN_LAYER, /isPinDrawn/, "an archived pin must leave the canvas");
});

test("wiring: the pin marker carries its status as a class, so colour follows status", () => {
  assert.match(
    PIN_LAYER,
    /<FeedbackPinMarkers\s+pins=\{pagePins\}/,
    "the layer must still hand the drawn pins to the marker layer",
  );
  assert.match(PIN_MARKERS, /class="fb-pin fb-\{state\}"/);
  assert.match(
    PIN_MARKERS,
    /\{@const state = pinVisualState\(pin\)\}/,
    "the class must follow the derived visual state (status + the partial overlay), not the bare status",
  );
  // The class name is INTERPOLATED, so Svelte cannot tell us a status has no
  // rule: name each one here instead, or a renamed state paints nothing.
  const styles = PIN_MARKERS.slice(PIN_MARKERS.indexOf("<style>"));
  for (const status of ["issued", "blocked", "fixed", "merged", "partial"]) {
    assert.match(styles, new RegExp(`\\.fb-${status}\\b`), `no rule for fb-${status}`);
  }
});

test("wiring: the partial marker is a real two-tone split, not opacity or a border tint", () => {
  // Pin 58a16ac781db, follow-on to #907: "probably need a half green half
  // orange comment icon for half fixed" - guard the literal split, since a
  // future pass tempted to "simplify" this into a single blended colour or a
  // border tint would silently lose the point of the request.
  assert.match(
    PIN_MARKERS,
    /fb-mark-half-open[\s\S]*fb-mark-half-fixed/,
    "both halves must render - one orange (open), one green (fixed)",
  );
  const styles = PIN_MARKERS.slice(PIN_MARKERS.indexOf("<style>"));
  assert.match(styles, /\.fb-mark-half-open[^{]*\{[^}]*clip-path:\s*inset\(0 50% 0 0\)/s);
  assert.match(styles, /\.fb-mark-half-fixed[^{]*\{[^}]*clip-path:\s*inset\(0 0 0 50%\)/s);
  assert.match(styles, /\.fb-mark-half-open[^{]*\{[^}]*color:\s*var\(--rb-orange\)/s);
  assert.match(styles, /\.fb-mark-half-fixed[^{]*\{[^}]*color:\s*var\(--rb-green\)/s);
});

test("wiring: the main comment control describes itself with the live pin status summary", () => {
  assert.match(WIDGET, /const commentPinTitle = \$derived\.by/);
  assert.match(WIDGET, /commentPinSummaryTitle\(feedbackState\.pins\)/);
  // Issue #927: no native title inside ControlExplainer; the summary rides on
  // aria-describedby so focus and screen readers still get it.
  const control = WIDGET.slice(WIDGET.indexOf('aria-label="Drop a comment pin"') - 500);
  assert.doesNotMatch(control.slice(0, 900), /title=\{commentPinTitle\}/);
  assert.match(control, /aria-describedby=\{summaryId\}/);
  assert.match(WIDGET, /<span id=\{summaryId\} class="fb-sr-only">\{commentPinTitle\}<\/span>/);
});

test("wiring: a pin under 3 days old is a yellow outline", () => {
  assert.match(PIN_MARKERS, /class:fb-new=\{isNewPin\(pin\.created_at, Date\.now\(\)\)\}/);
  const styles = PIN_MARKERS.slice(PIN_MARKERS.indexOf("<style>"));
  assert.match(styles, /\.fb-new:not\(\.fb-partial\) \.fb-mark path[\s\S]*fill:\s*none/);
  assert.match(styles, /\.fb-new:not\(\.fb-partial\) \.fb-mark path[\s\S]*stroke:\s*#ffb43a/);
});

test("wiring: fixed is an OUTLINE and merged is SOLID green", () => {
  // the maintainer's spec, verbatim: fixed = green outline, merged = solid green.
  const styles = PIN_MARKERS.slice(PIN_MARKERS.indexOf("<style>"));
  assert.match(styles, /\.fb-fixed[^{]*\{[^}]*fill:\s*none/s);
  assert.match(styles, /\.fb-merged[^{]*\{[^}]*fill:\s*currentColor/s);
});

test("wiring: blocked is a red marker, visually distinct from every other status", () => {
  const styles = PIN_MARKERS.slice(PIN_MARKERS.indexOf("<style>"));
  assert.match(styles, /\.fb-blocked\b[^{]*\{[^}]*color:\s*var\(--rb-red\)/s);
});

test("wiring: a blocked pin puts the one-sentence request above the rest of the agent note", () => {
  assert.match(PIN_CARD, /blockedPinRequest\((?:pin\.agent_note|turn\.text)\)/);
  assert.match(PIN_CARD, /class="fb-blocked-request"/);
});

test("wiring: the issue link is an anchor that opens in a new tab, safely", () => {
  assert.match(PIN_LAYER, /<FeedbackPinCard/, "the layer must render the pin card");
  const link = PIN_CARD.slice(PIN_CARD.indexOf("fb-issue-link"));
  assert.match(link, /target="_blank"/, "in the Tauri shell this hands off to the default browser");
  assert.match(link, /rel="noreferrer noopener"/);
});

test("wiring: the pin body renders the thread through pinThread so agent notes read under the original text", () => {
  assert.match(PIN_CARD, /import \{ pinThread \} from '\$lib\/rb\/feedback-pin-thread'/);
  assert.match(PIN_CARD, /\{#each thread as turn/);
  assert.match(PIN_CARD, /turn\.kind === 'opening'/);
  assert.match(PIN_CARD, /linkifyAgentNote\(turn\.text\)/);
});

test("wiring: closing a pin marks it seen, not merely opening it", () => {
  const open = PIN_LAYER.slice(PIN_LAYER.indexOf("function openPin"), PIN_LAYER.indexOf("function closePin"));
  const close = PIN_LAYER.slice(PIN_LAYER.indexOf("function closePin"), PIN_LAYER.indexOf("function startFollowOn"));
  assert.ok(open.length > 0 && close.length > 0, "if pin open/close handlers are gone then this guard asserts nothing");
  assert.doesNotMatch(open, /markPinSeen/, "opening must leave the unread dot visible while the pin is read");
  assert.match(close, /markPinSeen\(pinSeen, bodyPin\)/, "closing the read pin is what clears the blue dot");
});

test("wiring: the pin card's hint names the partial overlay so the maintainer isn't left guessing why the marker split", () => {
  assert.match(PIN_CARD, /pinVisualState\(pin\) === 'partial'/);
});

test("wiring: Archive and Follow-on are gated on pinIsDone, never always shown", () => {
  assert.match(PIN_CARD, /\{#if pinIsDone\(pin\)\}/);
});

test("wiring: window.__mdtPinSeen exposes get() and markSeen() for agent parity", () => {
  // Every UI interaction needs a programmatic twin; the seen stamp is the one
  // piece of this feature that lives only in the browser.
  assert.match(PIN_LAYER, /__mdtPinSeen/);
  assert.match(PIN_LAYER, /get:\s*\(\)/);
  assert.match(PIN_LAYER, /markSeen:/);
});

// ----- follow-on wiring (issue #914 review) --------------------------------
// A follow-on that reuses the ordinary addPin() flow, with the parent
// reference only prefilled into the same editable textarea as the new text,
// bypasses the dedicated /follow-on endpoint: deleting or replacing that
// prefill before saving creates an orphan pin with no link to its parent.
test("wiring: startFollowOn keeps the parent id OUT of the editable text", () => {
  const fn = PIN_LAYER.slice(
    PIN_LAYER.indexOf("function startFollowOn"),
    PIN_LAYER.indexOf("async function focusPinDraftTextarea"),
  );
  assert.ok(fn.length > 0, "if startFollowOn is gone then this guard asserts nothing");
  assert.match(
    fn,
    /followOn:\s*\{\s*parentId:\s*pin\.id/,
    "the parent id must be tracked separately from pinDraft.text",
  );
  assert.doesNotMatch(
    fn,
    /text:\s*followOnText\(pin\)/,
    "prefilling the editable text WITH the reference lets deleting it drop the link",
  );
});

test("wiring: savePinDraft sends a follow-on through submitFollowOn, never addPin", () => {
  const fn = DRAFT_BUBBLE.slice(
    DRAFT_BUBBLE.indexOf("async function savePinDraft"),
    DRAFT_BUBBLE.length,
  );
  assert.ok(fn.length > 0, "if savePinDraft is gone then this guard asserts nothing");
  const followOnBranch = fn.slice(fn.indexOf("submitted.followOn !== null"));
  assert.match(
    followOnBranch,
    /submitFollowOn\(submitted\.followOn\.parentId/,
    "a follow-on draft must save through the dedicated endpoint",
  );
  assert.doesNotMatch(
    followOnBranch.slice(0, followOnBranch.indexOf("return;")),
    /addPin\(/,
    "the follow-on branch must not fall through to the plain new-pin POST",
  );
});

// PR #1425 P1 round 3: a screenshot pasted into a follow-on draft was
// silently dropped because the follow-on branch above returned through
// `submitFollowOn` alone, before the attachment upload logic that only the
// plain-pin branch reached. The branch body up to its terminal `return;`
// must now reach `submitFollowOnWithAttachment` whenever a screenshot is
// staged, not exit before it.
test("wiring: savePinDraft routes a follow-on WITH a pending attachment through submitFollowOnWithAttachment, not just submitFollowOn", () => {
  const fn = DRAFT_BUBBLE.slice(
    DRAFT_BUBBLE.indexOf("async function savePinDraft"),
    DRAFT_BUBBLE.length,
  );
  assert.ok(fn.length > 0, "if savePinDraft is gone then this guard asserts nothing");
  const followOnBranch = fn.slice(
    fn.indexOf("submitted.followOn !== null"),
    fn.indexOf("submittedText === ''"),
  );
  assert.ok(
    followOnBranch.length > 0,
    "if the follow-on branch no longer precedes the plain-pin branch this guard asserts nothing",
  );
  const branchBody = followOnBranch.slice(0, followOnBranch.lastIndexOf("return;"));
  assert.match(
    branchBody,
    /followOnAttachment\s*=\s*pendingAttachment/,
    "the follow-on branch must read the staged screenshot, not ignore it",
  );
  assert.match(
    branchBody,
    /submitFollowOnWithAttachment\(\s*submitted\.followOn\.parentId/,
    "a follow-on save with a pending attachment must upload it through submitFollowOnWithAttachment",
  );
  // The regression: an early `return;` sitting between the follow-on-only
  // POST and the attachment branch would make the assertion above pass on
  // dead code that a real save never reaches. Guard against that shape
  // directly: no `return;` may appear before the attachment call.
  const beforeUpload = branchBody.slice(
    0,
    branchBody.indexOf("submitFollowOnWithAttachment("),
  );
  assert.doesNotMatch(
    beforeUpload,
    /return;/,
    "an early return before the attachment call would silently drop the staged screenshot again",
  );
});

test("wiring: savePinDraft only clears the draft whose own save completed", () => {
  const fn = DRAFT_BUBBLE.slice(
    DRAFT_BUBBLE.indexOf("async function savePinDraft"),
    DRAFT_BUBBLE.length,
  );
  assert.ok(fn.length > 0, "if savePinDraft is gone then this guard asserts nothing");
  assert.match(
    fn,
    /const submitted = pinDraft;/,
    "the draft being saved must be captured by identity before the awaits below",
  );
  const clears = fn.match(/if \(saved[\s\S]*?pinDraft = null;/g) ?? [];
  assert.equal(
    clears.length,
    2,
    "both the follow-on and plain-pin success paths clear pinDraft",
  );
  for (const clear of clears) {
    assert.match(
      clear,
      /pinDraft === submitted/,
      "a slow save must not clear a draft the reviewer has since replaced or cancelled",
    );
  }
});

// ----- draft focus wiring (pin 7070f52e2817) ----------------------------
test("wiring: both draft reveal paths use the shared post-render focus helper", () => {
  const followOn = PIN_LAYER.slice(
    PIN_LAYER.indexOf("function startFollowOn"),
    PIN_LAYER.indexOf("async function focusPinDraftTextarea"),
  );
  const placement = PIN_LAYER.slice(
    PIN_LAYER.indexOf("function handlePlacementPointerDown"),
    PIN_LAYER.indexOf("function handleEscape"),
  );

  assert.match(
    followOn,
    /void focusPinDraftTextarea\(\);/,
    "Follow-on must schedule focus without making its click handler await",
  );
  assert.match(
    placement,
    /void focusPinDraftTextarea\(\);/,
    "new-pin placement must schedule the same focus helper",
  );
  assert.match(
    DRAFT_BUBBLE,
    /async function focusPinDraftTextarea\(\): Promise<void> \{\s*await tick\(\);\s*if \(pinDraftTextarea === null\) \{\s*throw new Error\('pin draft textarea did not render before focus'\);\s*\}\s*pinDraftTextarea\.focus\(\);\s*\}/,
    "the shared helper must wait for the textarea to render before focusing it",
  );
  assert.match(
    PIN_LAYER,
    /<FeedbackPinDraftBubble[\s\S]*bind:this=\{draftBubble\}/,
    "the layer must hold a reference to call focusPinDraftTextarea() on",
  );
});

test("wiring: a newly dropped pin captures its UI kind and viewport dimensions", () => {
  const placement = PIN_LAYER.slice(
    PIN_LAYER.indexOf("function handlePlacementPointerDown"),
    PIN_LAYER.indexOf("function handleEscape"),
  );
  const save = DRAFT_BUBBLE.slice(
    DRAFT_BUBBLE.indexOf("async function savePinDraft"),
    DRAFT_BUBBLE.length,
  );
  assert.match(placement, /window\.innerWidth/);
  assert.match(placement, /window\.innerHeight/);
  assert.match(save, /ui:\s*pinUiKind\(/);
  assert.match(save, /viewport_width:/);
  assert.match(save, /viewport_height:/);
});

test("wiring: the revealed draft textarea owns the focus helper reference", () => {
  const textarea = DRAFT_BUBBLE.slice(
    DRAFT_BUBBLE.indexOf('<textarea'),
    DRAFT_BUBBLE.indexOf('</textarea>') + '</textarea>'.length,
  );
  assert.match(
    textarea,
    /bind:this=\{pinDraftTextarea\}/,
    "the draft textarea must bind the reference focused after render",
  );
});

test("the pin draft bubble clamps on-viewport with pinBodyPos, including after typed text changes", () => {
  assert.match(
    DRAFT_BUBBLE,
    /import \{[^}]*pinBodyPos[^}]*pinBodyStyle[^}]*\} from '\$lib\/rb\/feedback'/,
    "draft bubble must import pinBodyPos and pinBodyStyle from feedback",
  );
  assert.match(DRAFT_BUBBLE, /getBoundingClientRect\(\)/);
  assert.match(
    DRAFT_BUBBLE,
    /pinBodyPos\([\s\S]*window\.innerWidth[\s\S]*window\.innerHeight/,
    "reposition must clamp against the real viewport size",
  );
  assert.match(DRAFT_BUBBLE, /<svelte:window[\s\S]*onresize=\{_reposition\}/);
  assert.match(
    DRAFT_BUBBLE,
    /class="fb-bubble"[\s\S]*style=\{bodyStyle\}/,
    "the bubble root must use the measured bodyStyle, not pinStyle",
  );
  assert.doesNotMatch(DRAFT_BUBBLE, /style=\{pinStyle\(pinDraft\.point\)\}/);
  assert.match(
    DRAFT_BUBBLE,
    /void pinDraft\?\.text/,
    "typing must re-trigger the reposition path",
  );
  const styles = DRAFT_BUBBLE.slice(DRAFT_BUBBLE.indexOf("<style>"));
  assert.match(styles, /\.fb-bubble[^{]*\{[^}]*max-height:\s*320px/s);
});
