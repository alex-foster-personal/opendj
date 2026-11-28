/**
 * Section countdown from the playhead, the section spans and the beat grid
 * (#15556, parent #9658).
 *
 * Regression lines:
 *  - if bars come from a fixed BPM instead of the grid then a tempo change
 *    makes "DROP in N bars" wrong
 *  - if a partial bar rounds down then the countdown says the drop is a bar
 *    early
 *  - if the last span gets a next label, or no spans give a result, then the
 *    overlay draws a section that is not there
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

const SPANS = [
	{ start_s: 0, end_s: 30, label: 'Intro' },
	{ start_s: 30, end_s: 60, label: 'Drop' }
];

/** Beat times in ms from 0 to `untilMs`, at `bpm` until `changeAtMs`, then `bpm2`. */
function grid(bpm, untilMs, changeAtMs = Infinity, bpm2 = bpm) {
	const beats = [];
	let t = 0;
	while (t <= untilMs) {
		beats.push(t);
		t += 60_000 / (t < changeAtMs ? bpm : bpm2);
	}
	return beats;
}

before(async () => {
	mod = await loadTypeScriptModule('src/lib/components/rb/wave/section-countdown.ts');
});

test('half way through an Intro at 128 BPM the Drop is 8 bars away', () => {
	const result = mod.sectionCountdown(15_000, SPANS, grid(128, 60_000));
	assert.deepEqual(result, {
		currentIndex: 0,
		currentLabel: 'Intro',
		nextLabel: 'Drop',
		barsRemaining: 8
	});
	// A partial bar rounds up: just past 15 s is still 8 bars, not 7.
	assert.equal(mod.sectionCountdown(15_010, SPANS, grid(128, 60_000)).barsRemaining, 8);
});

test('a tempo change on the way counts the real grid beats, not a fixed BPM', () => {
	const beats = grid(128, 60_000, 22_500, 140);
	const counted = beats.filter((t) => t >= 15_000 && t < 30_000).length;
	const result = mod.sectionCountdown(15_000, SPANS, beats);
	assert.equal(result.barsRemaining, Math.ceil(counted / 4));
	assert.notEqual(result.barsRemaining, 8, 'a fixed 128 BPM would say 8');
});

test('last span has no next, before the first span counts to it, no spans is null', () => {
	const beats = grid(128, 60_000);
	assert.deepEqual(mod.sectionCountdown(45_000, SPANS, beats), {
		currentIndex: 1,
		currentLabel: 'Drop',
		nextLabel: null,
		barsRemaining: null
	});
	const late = [{ start_s: 15, end_s: 30, label: 'Intro' }];
	assert.deepEqual(mod.sectionCountdown(0, late, beats), {
		currentIndex: -1,
		currentLabel: null,
		nextLabel: 'Intro',
		barsRemaining: 8
	});
	assert.equal(mod.sectionCountdown(15_000, [], beats), null);
});
