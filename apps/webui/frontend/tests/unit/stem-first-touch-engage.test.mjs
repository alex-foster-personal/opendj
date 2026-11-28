// requirement: STEMS-16011
// [if] the first stem touch after a load shows a deck error [then] broken.
// [if] a stem command is dropped instead of applied after the engage [then] broken.
/**
 * #16009: the first stem touch after a deck load raised "no aligned artifact".
 *
 * AUDFID-02 holds a ready bundle silent while the deck plays the original
 * file. The first touch sets its value on the held stems and starts the
 * engage, which is async (the handoff chunk, the incoming latency, the deck
 * swap lock). Until the engage adopts, the deck has no held stems and its
 * processor is still the original file's, so the next stem command (a fader
 * drag sends a stream of them) threw `stems are ready: no aligned artifact`:
 * the red toast and the deck error banner on a deck that loaded fine.
 *
 * This file drives the REAL engine through real-engine-rig.mjs.
 */
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, describe, it } from 'node:test';

import { bundleRealEngine, startRealEngine } from './real-engine-rig.mjs';

const SID = 'c'.repeat(40);

/** @type {string} */
let bundleText;
/** @type {Awaited<ReturnType<typeof startRealEngine>>} */
let rig;

const deck = () => rig.deck(1);

describe(
	'the first stem touch after a load engages the held stems quietly (#16009)',
	{ concurrency: false },
	() => {
		before(async () => {
			bundleText = await bundleRealEngine();
		});

		beforeEach(async () => {
			rig = await startRealEngine(bundleText, { tracks: { [SID]: { title: 'Track C' } } });
			await rig.engine.load(1, SID);
			rig.stemParts(SID).release();
			await rig.stepUntil(
				() => deck().stems.status === 'ready',
				'the local stem bundle to read ready'
			);
			assert.equal(
				deck().stems.playback,
				'original',
				'a neutral bundle must be held, the deck playing the original file'
			);
		});

		afterEach(async () => {
			await rig.stop();
		});

		it('stem commands sent before the engage adopts raise no deck error', async () => {
			rig.engine.setStemGain(1, 'drums', 0.9);
			assert.doesNotThrow(
				() => rig.engine.setStemGain(1, 'drums', 0.8),
				'a stem command while the first-touch engage is in flight threw a deck error'
			);
			assert.doesNotThrow(() => rig.engine.setStemMute(1, 'vocal', true));
			await rig.stepUntil(
				() => deck().stems.playback === 'stems',
				'the first stem touch to engage the held bundle'
			);
			await rig.settle(10);
			assert.deepEqual(rig.errorToasts(), [], 'the first stem touch raised an error toast');
			assert.equal(rig.loadError(1), null, 'the first stem touch raised a deck error');
			assert.equal(deck().stems.status, 'ready');
		});

		it('stem commands sent before the engage adopts take effect after it', async () => {
			rig.engine.setStemGain(1, 'drums', 0.9);
			try {
				rig.engine.setStemGain(1, 'drums', 0.8);
				rig.engine.setStemMute(1, 'vocal', true);
			} catch {
				// The first test pins the throw; here only the outcome counts.
			}
			await rig.stepUntil(
				() => deck().stems.playback === 'stems',
				'the first stem touch to engage the held bundle'
			);
			await rig.settle(10);
			assert.equal(
				deck().stems.controls.drums.gain,
				0.8,
				'the second fader value was dropped by the engage'
			);
			assert.equal(
				deck().stems.controls.vocal.muted,
				true,
				'the mute sent during the engage was dropped'
			);
		});
	}
);
