// requirement: STEMPERF-15825
// [if] stemMuteTail runs at 128 BPM with a 0.75 tail [then] the send opens now and closes 0.75 beat later, and a 0 tail is no tail, [else stop].
// [if] bpm is 0, negative or non-finite, or the tail is not an allowed value [then] it throws naming the bad value, [else stop].
// [if] an exclusive DRUMS solo silences three stems, or an unmute lands inside a tail [then] three schedules come back and the cancel closes now, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let T;
before(async () => {
	T = await loadTypeScriptModule('src/lib/rb/stem-mute-tail.ts');
});

test('a 0.75 beat tail at 128 BPM opens now and closes 0.3516 s later; a 0 tail is null', () => {
	const s = T.stemMuteTail(128, 0.75, 10.0);
	assert.equal(s.openAt, 10.0);
	assert.equal(s.closeAt, 10.0 + (0.75 * 60) / 128);
	assert.ok(Math.abs(s.closeAt - s.openAt - 0.3516) < 1e-4);
	assert.equal(T.stemMuteTail(128, 0, 10.0), null);
	assert.deepEqual([...T.STEM_MUTE_TAIL_BEATS], [0, 0.5, 0.75, 1]);
});

test('a bad bpm or tail throws naming the value, with no default tempo', () => {
	for (const bpm of [0, -120, Number.NaN, Number.POSITIVE_INFINITY]) {
		assert.throws(() => T.stemMuteTail(bpm, 0.5, 1), new RegExp(`bpm .*${String(bpm)}`));
	}
	for (const tail of [0.25, 2, -1, Number.NaN]) {
		assert.throws(() => T.stemMuteTail(128, tail, 1), new RegExp(`beats .*${String(tail)}`));
	}
});

test('an exclusive DRUMS solo tails the other three stems, and an unmute 100 ms in closes now', () => {
	const tails = T.tailsForSolo(['vocal', 'drums', 'bass', 'other'], 'drums', 120, 1, 5);
	assert.deepEqual(
		tails.map((t) => t.stem),
		['vocal', 'bass', 'other']
	);
	for (const t of tails) assert.deepEqual([t.openAt, t.closeAt], [5, 5.5]);

	const one = T.stemMuteTail(120, 1, 5);
	assert.deepEqual(T.cancelTail(one, 5.1), { closeAt: 5.1 });
	assert.equal(T.cancelTail(one, 5.5), null, 'a tail that already closed has nothing to cancel');
});
