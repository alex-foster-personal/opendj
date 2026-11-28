// requirement: LINK-87
// requirement: LINK-88
// requirement: LINK-89
// [if] Link is on with no peer [then] the lane is 8 px; with a peer it is 14 px
// [if] a bar line is bar 1 of a 4-bar phrase [then] it is the red phrase start (numbers: LINK-108 below)
// [if] the lane is hovered [then] the explainer waits 1 s and says the mock's words
// requirement: LINK-108
// [if] the lane counts [then] it numbers BARS 1-4 within the 4-bar phrase on the bar lines, beat ticks unnumbered
// [if] the anchor is the MASTER phrase start [then] 1 sits on it (cross-laptop agreement: link-master-grid.test.mjs)
// [if] bars are narrower than 12 px or no peer is linked [then] no numbers are drawn
// requirement: LINK-110
// [if] Link reports a session tempo [then] the lane's left gutter reads it to one decimal with a hover title naming it
// [if] the session has no tempo yet [then] no BPM readout is shown (never a stale or invented number)
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let ll;
let lv;
before(async () => {
	ll = await loadTypeScriptModule('src/lib/rb/link/link-lane.ts');
	lv = await loadTypeScriptModule('src/lib/rb/link/link-view.ts');
});

describe('LINK lane', () => {
	test('collapses to 8 px with no peers', () => {
		assert.equal(ll.syncLaneHeightPx(false), 8);
		assert.equal(ll.syncLaneHeightPx(true), 14);
	});
	test('phrase starts', () => {
		assert.deepEqual(
			[0, 4, 16, -16, 32].map((b) => ll.isPhraseStart(b, 4, 0)),
			[true, false, true, true, true]
		);
		// P2-10: anchored on the shared session phrase, not raw beat 0.
		assert.deepEqual(
			[0, 4, 20, -12, 36].map((b) => ll.isPhraseStart(b, 4, 4)),
			[false, true, true, true, true]
		);
	});
	test('first beat matches fillSyncLaneGrid line 0', () => {
		const xs = new Float32Array(256);
		const db = new Uint8Array(256);
		const n = lv.fillSyncLaneGrid(xs, db, 17.25, 124, 4, 1000, 24, 0);
		const first = ll.syncLaneFirstBeat(17.25, 124, 24);
		assert.ok(n > 0);
		assert.equal(db[0], ((first % 4) + 4) % 4 === 0 ? 1 : 0);
		assert.ok(Math.abs(xs[0] - (500 + (first - 17.25) * (60 / 124) * (1000 / 24))) < 0.01);
	});
	test('explainer waits 1 s with the mock text', () => {
		assert.equal(ll.SYNC_LANE_TIP_DELAY_MS, 1000);
		assert.match(ll.SYNC_LANE_TIP_TEXT, /the shared beat both laptops play to/);
		assert.match(ll.SYNC_LANE_TIP_TEXT, /numbered 1 to 4 through each 4-bar phrase/);
		assert.match(ll.SYNC_LANE_TIP_TEXT, /MASTER deck/);
	});
});

describe('LINK lane counter (LINK-108, the maintainer Mon 12 Oct 2026 22:55: "phrase is 4 bars not beats - OK no that\'s smart")', () => {
	test('bar lines are numbered 1-4 through the phrase from the anchor; beat ticks are 0', () => {
		assert.deepEqual(
			[0, 4, 8, 12, 16, 20].map((b) => ll.laneBarInPhrase(b, 0, 4)),
			[1, 2, 3, 4, 1, 2]
		);
		assert.deepEqual(
			[1, 2, 3, 5].map((b) => ll.laneBarInPhrase(b, 0, 4)),
			[0, 0, 0, 0]
		);
		assert.deepEqual(
			[-4, -16, -15].map((b) => ll.laneBarInPhrase(b, 0, 4)),
			[4, 1, 0]
		);
		assert.deepEqual(
			[6, 10, 14, 18].map((b) => ll.laneBarInPhrase(b, 6, 4)),
			[1, 2, 3, 4]
		);
	});
	test('CONTROL: the #6466 beat count is gone (beat 1 of a bar is not numbered 2)', () => {
		assert.equal(ll.laneBarInPhrase(1, 0, 4), 0);
		assert.equal(ll.syncLaneNumber, undefined);
	});
	test('numbers drawn only with a peer and at least 12 px per bar', () => {
		assert.equal(ll.showBarNumbers(true, 124, 4, 1100, 24), true); // ~91 px a bar, the normal lane
		assert.equal(ll.showBarNumbers(true, 124, 4, 120, 24), false); // ~9.9 px a bar
		assert.equal(ll.showBarNumbers(false, 124, 4, 1100, 24), false);
		assert.equal(ll.showBarNumbers(true, 0, 4, 1100, 24), false);
	});
});

describe('LINK lane BPM readout (LINK-110, the maintainer: "LINK BPM isn\'t visible on the link click track on LHS")', () => {
	test('reads the session tempo to one decimal with a hover title', () => {
		const r = ll.syncLaneBpmReadout(127.96);
		assert.equal(r.text, '128.0');
		assert.match(r.title, /Link session tempo/);
		assert.match(r.title, /127\.96/);
	});
	test('no tempo, no readout', () => {
		assert.equal(ll.syncLaneBpmReadout(null), null);
		assert.equal(ll.syncLaneBpmReadout(0), null);
		assert.equal(ll.syncLaneBpmReadout(Number.NaN), null);
	});
});
