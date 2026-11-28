/**
 * DIALQ: queued dial and fader moves count beats on the master grid (private-path-redacted).
 *
 * Regression lines:
 * - if Opt (next bar) on a downbeat does not start on the NEXT downbeat then broken
 * - if Shift (next phrase) does not land on a 4-bar boundary from the grid's first downbeat then broken
 * - if Cmd+Opt (next beat) does not start on the first beat after now then broken
 * - if 3.5 beats before the start the countdown is not 4 then broken
 * - if an empty grid does not fall back to seconds (1, 4, 16 s) then broken
 * - if a move on deck 2 is placed at deck 1's track ms when deck 2 plays faster then broken
 * - if the countdown label for seconds lacks the s then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let t;
let ck;

before(async () => {
	t = await loadTypeScriptModule('src/lib/rb/dial-queue-timing.ts');
	ck = await loadTypeScriptModule('src/lib/rb/commanded-keys.ts');
});

/** 128 BPM-ish grid: a beat every 500 ms from 1000 ms, a downbeat every 4 beats. */
function grid(beats = 400) {
	return Array.from({ length: beats }, (_, i) => ({ n: (i % 4) + 1, time_ms: 1000 + i * 500 }));
}

test('modifier sets map to now, beat, bar and phrase; Cmd alone and other chords are not queue points', () => {
	const m = (o) => ({ metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...o });
	assert.equal(ck.dialQueueAtOf(m({})), 'now');
	assert.equal(ck.dialQueueAtOf(m({ metaKey: true, altKey: true })), 'beat');
	assert.equal(ck.dialQueueAtOf(m({ ctrlKey: true, altKey: true })), 'beat');
	assert.equal(ck.dialQueueAtOf(m({ altKey: true })), 'bar');
	assert.equal(ck.dialQueueAtOf(m({ shiftKey: true })), 'phrase');
	assert.equal(ck.dialQueueAtOf(m({ metaKey: true })), null);
	assert.equal(ck.dialQueueAtOf(m({ metaKey: true, shiftKey: true })), null);
	assert.equal(ck.dialQueueAtOf(m({ altKey: true, shiftKey: true })), null);
});

test('digits come from event.code first, so Opt and Shift digits still read', () => {
	assert.equal(ck.dialDigitOf({ key: '£', code: 'Digit3' }), 3);
	assert.equal(ck.dialDigitOf({ key: '&', code: 'Digit7' }), 7);
	assert.equal(ck.dialDigitOf({ key: '7', code: 'Numpad7' }), 7);
	assert.equal(ck.dialDigitOf({ key: '0', code: 'Digit0' }), null);
	assert.equal(ck.dialDigitOf({ key: 'a', code: 'KeyA' }), null);
});

test('next beat, bar and phrase start strictly after now, on the grid', () => {
	const g = grid();
	// 1000 + 4*500 = 3000 is a downbeat; standing exactly on it.
	assert.deepEqual(t.resolveDialQueueStart('beat', 3000, g), { unit: 'beats', start_ms: 3500 });
	assert.deepEqual(t.resolveDialQueueStart('bar', 3000, g), { unit: 'beats', start_ms: 5000 });
	assert.deepEqual(t.resolveDialQueueStart('bar', 3100, g), { unit: 'beats', start_ms: 5000 });
	// 4 bars = 16 beats = 8 s: phrase starts at 1000, 9000, 17000.
	assert.deepEqual(t.resolveDialQueueStart('phrase', 3000, g), { unit: 'beats', start_ms: 9000 });
	assert.deepEqual(t.resolveDialQueueStart('phrase', 1000, g), { unit: 'beats', start_ms: 9000 });
	assert.deepEqual(t.resolveDialQueueStart('phrase', 9000, g), { unit: 'beats', start_ms: 17000 });
	assert.deepEqual(t.resolveDialQueueStart('now', 3210, g), { unit: 'beats', start_ms: 3210 });
});

test('past the grid end a queue point throws no_grid instead of guessing', () => {
	assert.throws(() => t.resolveDialQueueStart('phrase', 1000, grid(12)), /no_grid/);
});

test('no grid falls back to seconds: 1, 4 and 16 s, now = 0', () => {
	assert.deepEqual(t.resolveDialQueueStart('beat', 500, []), { unit: 'seconds', delay_ms: 1000 });
	assert.deepEqual(t.resolveDialQueueStart('bar', 500, null), { unit: 'seconds', delay_ms: 4000 });
	assert.deepEqual(t.resolveDialQueueStart('phrase', 500, []), {
		unit: 'seconds',
		delay_ms: 16000
	});
	assert.deepEqual(t.resolveDialQueueStart('now', 500, []), { unit: 'seconds', delay_ms: 0 });
});

test('countdown is the whole beats left: 4 at 3.5 beats out, 1 in the last beat, 0 once started', () => {
	const g = grid();
	assert.equal(t.beatsUntil(g, 3250, 5000), 4); // beats 3500, 4000, 4500, 5000
	assert.equal(t.beatsUntil(g, 4600, 5000), 1);
	assert.equal(t.beatsUntil(g, 5000, 5000), 0);
	assert.equal(t.beatsUntil(g, 5200, 5000), 0);
	assert.equal(t.msToNextBeat(g, 3250), 250);
	assert.equal(t.beatLengthMs(g, 3250), 500);
	assert.equal(t.secondsUntil(0, 3500), 4);
	assert.equal(t.secondsUntil(3400, 3500), 1);
	assert.equal(t.secondsUntil(3600, 3500), 0);
});

test('a clock-deck time maps onto another deck by both speeds', () => {
	const clock = { position_ms: 10_000, speed: 1 };
	assert.equal(t.clockMsOnDeck(12_000, clock, { position_ms: 10_000, speed: 1 }), 12_000);
	assert.equal(t.clockMsOnDeck(12_000, clock, { position_ms: 50_000, speed: 1.05 }), 52_100);
	assert.throws(() => t.clockMsOnDeck(12_000, clock, { position_ms: 0, speed: 0 }), RangeError);
});

test('countdown labels say beats bare and seconds with s', () => {
	assert.equal(t.countdownLabel(4, 'beats'), '4');
	assert.equal(t.countdownLabel(3, 'seconds'), '3s');
});

test('in_beats N starts on the Nth grid beat after now; seconds with no grid; refuses 0', () => {
	const g = grid();
	assert.deepEqual(t.resolveDialQueueStartInBeats(1, 3000, g), { unit: 'beats', start_ms: 3500 });
	assert.deepEqual(t.resolveDialQueueStartInBeats(8, 3000, g), { unit: 'beats', start_ms: 7000 });
	assert.deepEqual(t.resolveDialQueueStartInBeats(8, 3000, []), {
		unit: 'seconds',
		delay_ms: 8000
	});
	assert.throws(() => t.resolveDialQueueStartInBeats(0, 3000, g), RangeError);
	assert.throws(() => t.resolveDialQueueStartInBeats(500, 3000, g), /no_grid/);
});
