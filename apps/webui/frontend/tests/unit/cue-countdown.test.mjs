// [if] a memory cue sits 9 beats ahead on a 120 BPM grid [then] the countdown is 2 bars 1 beat and reads 2.1, [else stop]
// [if] a hot cue is 3 beats ahead and a memory cue 5 [then] the hot cue is counted; a cue at the playhead is not ahead, [else stop]
// [if] no cue is ahead or the grid has under 2 beats [then] the result is null and reads as an empty string, never NaN, [else stop]
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let countdown;

before(async () => {
	countdown = await loadTypeScriptModule('src/lib/rb/cue-countdown.ts');
});

/** A 120 BPM grid: one beat every 0.5 s, bar ticks on every fourth. */
function grid(count) {
	return Array.from({ length: count }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 }));
}

function cue(kind, beat) {
	return {
		kind,
		slot: kind === 'hot_cue' ? 'A' : null,
		in_ms: beat * 500,
		out_ms: null,
		is_loop: false,
		active_loop: false,
		beat_loop_size: null,
		color_table_index: null,
		comment: null
	};
}

test('a memory cue nine beats ahead counts down as 2.1', () => {
	const memory = cue('memory', 9);
	const result = countdown.nextCueCountdown([memory], grid(32), 0);
	assert.deepEqual(result, { bars: 2, beats: 1, cue: memory });
	assert.equal(countdown.formatCueCountdown(result), '2.1');
});

test('the nearest cue ahead of any kind wins, and a cue at the playhead is not ahead', () => {
	const atPlayhead = cue('memory', 4);
	const hot = cue('hot_cue', 7);
	const memory = cue('memory', 9);
	const result = countdown.nextCueCountdown([memory, atPlayhead, hot], grid(32), 4 * 500);
	assert.equal(result?.cue, hot);
	assert.deepEqual([result?.bars, result?.beats], [0, 3]);
});

test('nothing ahead or a grid under two beats is null and an empty string', () => {
	const behind = countdown.nextCueCountdown([cue('memory', 2)], grid(32), 8 * 500);
	assert.equal(behind, null);
	assert.equal(countdown.formatCueCountdown(behind), '');
	const noGrid = countdown.nextCueCountdown([cue('memory', 9)], grid(1), 0);
	assert.equal(noGrid, null);
	assert.equal(countdown.formatCueCountdown(noGrid), '');
	assert.equal(countdown.formatCueCountdown(countdown.nextCueCountdown([], [], 0)), '');
});
