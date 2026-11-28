// [if] a 4-beat beat loop is set in bar 5 of a 64 s, 124 BPM, bar1_ms 250 track [then] loop in is barTimeMs(spec, 5) and loop out is beatTimeMs(spec, 20) within 1 ms, [else stop].
// [if] the grid's bar1_ms moves from 250 to 500 [then] both expected edges move by 250 ms and the loop still lands on them within 1 ms, [else stop].
/**
 * Beat-loop placement pinned on a known grid (#15730, on the rig track spec of
 * #15728). The beat_loop command's handler in performance-ipc.svelte.ts makes
 * exactly `engine.engageBeatLoop(command.deck, command.beats, command.start_ms)`;
 * that module is not in the rig bundle, so the test makes the same call with a
 * beat_loop command object. Every expected edge comes from the grid helpers.
 */
import assert from 'node:assert/strict';
import { afterEach, before, describe, it } from 'node:test';

import { barTimeMs, beatTimeMs, bundleRealEngine, startRealEngine } from './real-engine-rig.mjs';

globalThis.location ??= { search: '' };

const SID = 'c'.repeat(40);
const BEATS_PER_BAR = 4;
const LOOP_BEATS = 4;
const LOOP_BAR = 5;
/** 0-based index of the loop bar's downbeat, and of the beat the loop ends on. */
const LOOP_IN_BEAT = (LOOP_BAR - 1) * BEATS_PER_BAR;
const LOOP_OUT_BEAT = LOOP_IN_BEAT + LOOP_BEATS;
const TOLERANCE_MS = 1;

const specWith = (bar1Ms) => ({
	title: 'Known grid',
	seconds: 64,
	grid: { bpm: 124, bar1_ms: bar1Ms }
});

/** @type {string} */
let bundleText;
/** @type {Awaited<ReturnType<typeof startRealEngine>> | null} */
let rig = null;

/** Load `spec` on deck 1, park the playhead on bar 5's third beat and set a 4-beat loop. */
async function loopEdgesAt(spec) {
	rig = await startRealEngine(bundleText, { tracks: { [SID]: spec } });
	await rig.engine.load(1, SID, { stems: false });
	await rig.waitFor(
		() => rig.deck(1).stable_id === SID && (rig.deck(1).anlz?.beatgrid?.beats?.length ?? 0) > 0,
		'track loaded with its grid'
	);
	const parkMs = beatTimeMs(spec, LOOP_IN_BEAT + 2);
	await rig.engine.cueJump(1, parkMs);
	await rig.waitFor(
		() => Math.abs(rig.deck(1).position_ms - parkMs) < TOLERANCE_MS,
		'playhead parked in bar 5'
	);
	assert.ok(
		rig.deck(1).position_ms > barTimeMs(spec, LOOP_BAR) &&
			rig.deck(1).position_ms < barTimeMs(spec, LOOP_BAR + 1),
		'if the playhead is not inside bar 5 then the loop below is not set from bar 5, broken'
	);
	const command = { type: 'beat_loop', deck: 1, beats: LOOP_BEATS };
	await rig.engine.engageBeatLoop(command.deck, command.beats, command.start_ms);
	await rig.waitFor(() => rig.deck(1).loop?.engaged === true, 'beat loop engaged');
	const { in_ms, out_ms, beat_length } = rig.deck(1).loop;
	return { in_ms, out_ms, beat_length };
}

function assertLoopOnGrid(spec, loop) {
	assert.ok(
		Math.abs(loop.in_ms - barTimeMs(spec, LOOP_BAR)) <= TOLERANCE_MS,
		`if loop in is not bar 5's downbeat then broken: in_ms ${loop.in_ms}, expected ${barTimeMs(spec, LOOP_BAR)}`
	);
	assert.ok(
		Math.abs(loop.out_ms - beatTimeMs(spec, LOOP_OUT_BEAT)) <= TOLERANCE_MS,
		`if loop out is not beat 20 then broken: out_ms ${loop.out_ms}, expected ${beatTimeMs(spec, LOOP_OUT_BEAT)}`
	);
	assert.equal(loop.beat_length, LOOP_BEATS, 'if the loop is not 4 beats long then broken');
}

describe('real-engine rig: beat-loop edges on a known 124 BPM grid', { concurrency: false }, () => {
	before(async () => {
		bundleText = await bundleRealEngine();
	});

	afterEach(async () => {
		if (rig === null) return;
		await rig.stop();
		assert.deepEqual(
			rig.tickFailures().map((row) => row.message),
			[],
			'the real presentation frame threw under this harness, so nothing above measured the engine'
		);
		rig = null;
	});

	it('a 4-beat loop set in bar 5 spans bar 5 beat 1 to beat 20 of a 124 BPM grid', async () => {
		const spec = specWith(250);
		assertLoopOnGrid(spec, await loopEdgesAt(spec));
	});

	it('moving bar1_ms from 250 to 500 moves both expected edges by 250 ms and the loop follows', async () => {
		const early = specWith(250);
		const late = specWith(500);
		const inShift = barTimeMs(late, LOOP_BAR) - barTimeMs(early, LOOP_BAR);
		const outShift = beatTimeMs(late, LOOP_OUT_BEAT) - beatTimeMs(early, LOOP_OUT_BEAT);
		assert.ok(
			Math.abs(inShift - 250) < 1e-6,
			`if loop in's expected time does not move by 250 ms then broken: ${inShift}`
		);
		assert.ok(
			Math.abs(outShift - 250) < 1e-6,
			`if loop out's expected time does not move by 250 ms then broken: ${outShift}`
		);
		assertLoopOnGrid(late, await loopEdgesAt(late));
	});
});
