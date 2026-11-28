// requirement: DECKUX-16907
// [if] REV turns on while a deck plays [then] the published playhead moves backwards and PLAY stays lit, [else stop].
// [if] REV reaches the track start [then] the deck stops at 0, [else stop].
// [if] REV turns off with SLIP on [then] the deck resumes forward at the position forward play would have reached, [else stop].
/**
 * DECKUX-16907: deck REV through the REAL engine (real-engine-rig.mjs): the
 * performance dispatcher's `engine.setReverse`, the presentation frame and the
 * forward processor's schedule, with only the AudioContext and fetch faked.
 */
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, describe, it } from 'node:test';

import { atRest, audiblyPlaying, bundleRealEngine, startRealEngine } from './real-engine-rig.mjs';

globalThis.location ??= { search: '' };

const SID = 'c'.repeat(40);
let bundleText;
let rig;
const deck = () => rig.deck(1);

async function loadAndPlayFrom(positionMs) {
	await rig.engine.load(1, SID, { stems: false });
	await rig.engine.quantizedSeek(1, positionMs, true);
	await rig.engine.play(1);
	await rig.stepUntil(() => audiblyPlaying(deck()), 'audibly playing');
}

describe('deck REV through the real engine (DECKUX-16907)', { concurrency: false }, () => {
	before(async () => {
		bundleText = await bundleRealEngine();
	});
	beforeEach(async () => {
		rig = await startRealEngine(bundleText, {
			tracks: { [SID]: { title: 'Track C', seconds: 8 } }
		});
	});
	afterEach(async () => {
		await rig.stop();
		assert.deepEqual(
			rig.tickFailures().map((row) => row.message),
			[],
			'the presentation frame threw'
		);
	});

	it('plays backwards at the deck tempo and keeps PLAY lit', async () => {
		await loadAndPlayFrom(4000);
		await rig.engine.setReverse(1, true);
		assert.equal(deck().reverse_enabled, true);
		await rig.stepFrames(3);
		const start = deck().position_ms;
		await rig.stepFrames(60); // one second of frames at 60 Hz
		const moved = start - deck().position_ms;
		assert.ok(Math.abs(moved - 1000) < 40, `REV moved the playhead ${moved} ms in 1 s at tempo 1`);
		assert.equal(deck().playing, true, 'PLAY went dark while REV played');
		assert.deepEqual(rig.unexpectedPauseRows(), [], 'REV was reported as an unexpected stop');
	});

	it('reaching the track start stops the deck at 0', async () => {
		await loadAndPlayFrom(500);
		await rig.engine.setReverse(1, true);
		await rig.stepUntil(() => atRest(deck()), 'at rest at the track start');
		assert.equal(deck().position_ms, 0);
		assert.equal(deck().reverse_enabled, true, 'REV stays lit at the start (rekordbox)');
	});

	it('REV off without SLIP resumes forward play from the reverse playhead', async () => {
		await loadAndPlayFrom(4000);
		await rig.engine.setReverse(1, true);
		await rig.stepFrames(60);
		const reversedTo = deck().position_ms;
		await rig.engine.setReverse(1, false);
		await rig.stepUntil(
			() => audiblyPlaying(deck()) && deck().position_ms > reversedTo + 100,
			'forward again'
		);
		assert.ok(
			deck().position_ms < 4000,
			`resumed at ${deck().position_ms}, not from the reverse playhead`
		);
	});

	it('REV off with SLIP on resumes where forward play would have been', async () => {
		await loadAndPlayFrom(3000);
		await rig.engine.setSlip(1, true);
		await rig.engine.setReverse(1, true);
		assert.equal(deck().slip_active, true, 'SLIP did not start its hidden playhead under REV');
		await rig.stepFrames(60);
		assert.ok(deck().position_ms < 2400, `REV playhead ${deck().position_ms}`);
		assert.ok(deck().slip_position_ms > 3900, `SLIP hidden playhead ${deck().slip_position_ms}`);
		await rig.engine.setReverse(1, false);
		await rig.stepUntil(() => audiblyPlaying(deck()), 'forward again');
		assert.ok(
			deck().position_ms > 3900,
			`resumed at ${deck().position_ms}, not at the SLIP position`
		);
		assert.equal(deck().slip_active, false);
	});

	it('PAUSE while reversing parks at the reverse playhead; a seek while reversing is refused by name', async () => {
		await loadAndPlayFrom(4000);
		await rig.engine.setReverse(1, true);
		await rig.stepFrames(30);
		await assert.rejects(rig.engine.quantizedSeek(1, 1000, true), /REVERSE_UNSUPPORTED/);
		await rig.engine.pause(1);
		assert.equal(atRest(deck()), true);
		assert.ok(
			deck().position_ms < 3800 && deck().position_ms > 3300,
			`parked at ${deck().position_ms}`
		);
		assert.deepEqual(rig.unexpectedPauseRows(), []);
	});
});
