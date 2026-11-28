/**
 * BASSCLASH-17102: the live bass clash detector and the non-master LOW duck.
 *
 * - if two audible decks with strong low bands for 4 beats do not raise the clash then broken
 * - if a single bass deck, or a deck with its fader down, raises the clash then broken
 * - if the clash flickers off on one quiet frame (no hysteresis) then broken
 * - if the user's own LOW cut does not clear the clash then broken
 * - if the duck jumps instead of ramping, or does not restore on clear, then broken
 * - if the duck fights a user-moved LOW knob then broken
 * - if the duck writes while auto-duck is off then broken
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import {
	BASS_CLASH_CONFIG as CFG,
	initialClashState,
	stepClashDetector,
	stepDuck,
	userLowKnob
} from '../../src/lib/rb/bass-clash.ts';

const BEAT_MS = 500; // 120 BPM
const frame = (deck, over = {}) => ({
	deck,
	playing: true,
	lowDb: -12,
	userLowEqDb: 0,
	busGain: 1,
	...over
});

function run(state, frames, ms, step = 50) {
	for (let t = 0; t < ms; t += step) state = stepClashDetector(state, frames, step, 120);
	return state;
}

test('two strong audible basslines raise BASS CLASH only after ON_BEATS beats', () => {
	const both = [frame(1), frame(2)];
	let s = run(initialClashState(), both, CFG.ON_BEATS * BEAT_MS - 100);
	assert.equal(s.clashing, false, 'must not fire before ON_BEATS');
	s = run(s, both, 200);
	assert.equal(s.clashing, true);
	assert.deepEqual(s.decks, [1, 2]);
});

test('one bass deck, a closed fader or a stopped deck never clash', () => {
	for (const second of [
		frame(2, { lowDb: -60 }),
		frame(2, { busGain: 0.1 }),
		frame(2, { playing: false })
	]) {
		const s = run(initialClashState(), [frame(1), second], 10 * BEAT_MS);
		assert.equal(s.clashing, false, JSON.stringify(second));
	}
});

test('the user LOW cut counts: a killed LOW is not a clash', () => {
	const s = run(initialClashState(), [frame(1), frame(2, { userLowEqDb: -26 })], 10 * BEAT_MS);
	assert.equal(s.clashing, false);
});

test('hysteresis: a short dip keeps the clash, OFF_BEATS of quiet clears it', () => {
	let s = run(initialClashState(), [frame(1), frame(2)], 3000);
	assert.equal(s.clashing, true);
	const dip = [frame(1), frame(2, { lowDb: -60 })];
	s = run(s, dip, CFG.OFF_BEATS * BEAT_MS - 100);
	assert.equal(s.clashing, true, 'one short dip must not clear');
	s = run(s, [frame(1), frame(2)], 100);
	s = run(s, dip, CFG.OFF_BEATS * BEAT_MS + 100);
	assert.equal(s.clashing, false);
	assert.deepEqual(s.decks, []);
});

test('detector refuses a negative frame length', () => {
	assert.throws(() => stepClashDetector(initialClashState(), [], -1, 120), RangeError);
});

test('duck ramps the LOW down over DUCK_DOWN_S, then restores the user knob on clear', () => {
	let st = null,
		knob = 0.5,
		writes = 0;
	for (let t = 0; t < CFG.DUCK_DOWN_S * 1000 + 100; t += 50) {
		const step = stepDuck(st, { enabled: true, shouldDuck: true, knobNow: knob, dtMs: 50 });
		if (step.write !== null) {
			assert.ok(Math.abs(step.write - knob) < 0.05, 'ramp, not a jump');
			knob = step.write;
			writes++;
		}
		st = step.state;
	}
	assert.equal(knob, CFG.DUCK_TARGET_KNOB);
	assert.ok(writes > 5);
	assert.equal(userLowKnob(st, knob), 0.5, 'detector still sees the user knob');
	for (let t = 0; t < CFG.DUCK_RESTORE_S * 1000 + 100; t += 50) {
		const step = stepDuck(st, { enabled: true, shouldDuck: false, knobNow: knob, dtMs: 50 });
		if (step.write !== null) knob = step.write;
		st = step.state;
	}
	assert.equal(knob, 0.5);
	assert.equal(st, null);
});

test('a user-moved LOW knob stops the duck and is never written again', () => {
	let st = stepDuck(null, { enabled: true, shouldDuck: true, knobNow: 0.5, dtMs: 200 }).state;
	const moved = stepDuck(st, { enabled: true, shouldDuck: true, knobNow: 0.8, dtMs: 50 });
	assert.equal(moved.write, null);
	assert.equal(moved.state.phase, 'overridden');
	const again = stepDuck(moved.state, { enabled: true, shouldDuck: true, knobNow: 0.8, dtMs: 50 });
	assert.equal(again.write, null);
	assert.equal(
		stepDuck(again.state, { enabled: true, shouldDuck: false, knobNow: 0.8, dtMs: 50 }).state,
		null
	);
});

test('auto-duck off never writes; a knob already below the target is left alone', () => {
	assert.deepEqual(stepDuck(null, { enabled: false, shouldDuck: true, knobNow: 0.5, dtMs: 50 }), {
		state: null,
		write: null
	});
	const low = stepDuck(null, { enabled: true, shouldDuck: true, knobNow: 0.05, dtMs: 50 });
	assert.equal(low.write, null);
});
