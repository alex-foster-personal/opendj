// requirement: SETREC-15874
// [if] minutes is 10 and every observation is unheard from t=0 [then] observe returns null at 9:59, stop at 10:00 and null after, [else stop].
// [if] a heard observation arrives at 9:00 [then] the silence clock restarts and stop comes at 19:00, [else stop].
// [if] minutes is null, 0 or non-finite [then] null disables the timer and 0 or non-finite throws naming the value, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let S;
before(async () => {
	S = await loadTypeScriptModule('src/lib/sets/silence-auto-stop.ts');
});

const min = (m, s = 0) => (m * 60 + s) * 1000;

test('ten unheard minutes stop once, at 10:00', () => {
	const timer = S.createSilenceAutoStop({ minutes: 10 });
	assert.equal(timer.observe(false, 0), null);
	assert.equal(timer.observe(false, min(9, 59)), null);
	assert.equal(timer.observe(false, min(10)), 'stop');
	assert.equal(timer.observe(false, min(10, 1)), null);
	assert.equal(timer.observe(false, min(30)), null);
	timer.reset();
	assert.equal(timer.observe(false, min(40)), null, 'a new recording starts its own clock');
	assert.equal(timer.observe(false, min(50)), 'stop');
});

test('a heard observation at 9:00 restarts the clock, so stop comes at 19:00', () => {
	const timer = S.createSilenceAutoStop({ minutes: 10 });
	assert.equal(timer.observe(false, 0), null);
	assert.equal(timer.observe(true, min(9)), null);
	assert.equal(timer.observe(false, min(10)), null);
	assert.equal(timer.observe(false, min(18, 59)), null);
	assert.equal(timer.observe(false, min(19)), 'stop');
});

test('null disables the timer; 0 or non-finite minutes throw naming the value', () => {
	const off = S.createSilenceAutoStop({ minutes: null });
	assert.equal(off.observe(false, 0), null);
	assert.equal(off.observe(false, min(600)), null);
	for (const minutes of [0, -5, Number.NaN, Number.POSITIVE_INFINITY]) {
		assert.throws(() => S.createSilenceAutoStop({ minutes }), new RegExp(String(minutes)));
	}
});
