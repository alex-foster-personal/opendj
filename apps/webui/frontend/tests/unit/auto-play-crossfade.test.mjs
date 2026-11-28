/**
 * AUTOPLAY-13565: AutoPlay volume handoff spans 4-8 bars via fader and crossfader IPC.
 */
import assert from 'node:assert/strict';
import { before, describe, it, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let crossfade;
let handoff;
let planBars;

const BEAT_S = 60 / 128;

function beats(totalBars) {
	const out = [];
	for (let i = 0; i < totalBars * 4; i += 1) {
		out.push({ n: (i % 4) + 1, bpm: 128, t: i * BEAT_S });
	}
	return out;
}

function baseInput(overrides = {}) {
	const grid = beats(32);
	return {
		handoff_id: 'test-handoff',
		source_deck: 1,
		follower_deck: 2,
		mix_pair: null,
		outgoing_beats: grid,
		anchor: { context_sec: 100, position_ms: 60_000, pitch: 1 },
		source_fader: 1,
		follower_target_fader: 1,
		crossfader: 0.5,
		source_assign: 'A',
		follower_assign: 'B',
		...overrides
	};
}

before(async () => {
	crossfade = await loadTypeScriptModule('src/lib/rb/auto-play-crossfade.ts');
	handoff = await loadTypeScriptModule('src/lib/rb/auto-play-handoff.ts');
	planBars = await loadTypeScriptModule('src/lib/rb/plan-bars.ts');
});

test('[if] both decks are loaded for handoff [then] schedule spans 4-8 bars with fader and crossfader, [else stop].', () => {
	const schedule = crossfade.buildAutoPlayCrossfadeSchedule(baseInput());
	const bars = crossfade.resolveAutoPlayCrossfadeBars(null, beats(32), 60_000);
	assert.ok(bars >= crossfade.AUTO_PLAY_CROSSFADE_MIN_BARS);
	assert.ok(bars <= crossfade.AUTO_PLAY_CROSSFADE_MAX_BARS);
	const faders = schedule.filter((step) => step.type === 'fader');
	const xfade = schedule.filter((step) => step.type === 'crossfader');
	assert.ok(faders.length >= bars + 1);
	assert.equal(xfade.length, faders.length / 2);
	const durations = faders.map((step) => step.at_context_sec);
	assert.ok(durations.at(-1) - durations[0] > 0, 'fade spans time, not a cut');
	assert.ok(faders.every((step) => step.at_context_sec !== undefined && step.step_id));
});

test('[if] mix windows are present [then] fade bars follow the window clamp, [else stop].', () => {
	const bars = crossfade.resolveAutoPlayCrossfadeBars(
		{ phrase_analysis: true, out: { max_bars: 12 }, in: { max_bars: 6 } },
		beats(32),
		60_000
	);
	assert.equal(bars, 6);
});

test('[if] a fader step carries at_context_sec [then] dispatcher uses scheduleStep path, [else stop].', () => {
	const dispatched = [];
	const forgotten = [];
	const runner = crossfade.createAutoPlayCrossfadeDispatcher({
		dispatch: async (cmd) => {
			dispatched.push(cmd);
		},
		forgetStep: (id) => forgotten.push(id),
		contextNowSec: () => 100,
		stillArmed: () => true
	});
	const schedule = crossfade.buildAutoPlayCrossfadeSchedule(baseInput());
	runner.start(schedule);
	assert.ok(dispatched.some((cmd) => cmd.type === 'fader' && cmd.at_context_sec !== undefined));
	runner.cancel();
	assert.ok(forgotten.length > 0);
});

function fakeSteps({
	ready = true,
	stemsSettleAfter = 0,
	disarmAfter = null,
	disarmOnSleep = null
} = {}) {
	const log = [];
	let armed = true;
	let onDeck = 'next-1';
	let sleeps = 0;
	const step = (name, effect) => async () => {
		log.push(name);
		effect?.();
		if (disarmAfter === name) armed = false;
		return name === 'beatSync' ? null : undefined;
	};
	return {
		log,
		sleeps: () => sleeps,
		steps: {
			stillArmed: () => armed,
			followerStableId: () => onDeck,
			unload: step('unload', () => {
				onDeck = null;
			}),
			load: async () => {
				log.push('load');
			},
			beatSync: step('beatSync'),
			followerReadyForPlay: () => ready,
			followerStemsSettled: () => sleeps >= stemsSettleAfter,
			sleep: async () => {
				sleeps += 1;
				if (disarmOnSleep === sleeps) armed = false;
			},
			primeFollowerFader: step('primeFader'),
			buildCrossfade: () => [
				{
					type: 'fader',
					deck: 1,
					value: 0.5,
					at_context_sec: 101,
					step_id: 'a'
				},
				{ type: 'crossfader', value: 0.6, at_context_sec: 101, step_id: 'b' }
			],
			runCrossfade: (schedule) => {
				log.push(`crossfade:${schedule.length}`);
				return () => log.push('crossfadeCancel');
			},
			play: step('play'),
			notifySyncSkip: () => {},
			onPlayDispatched: () => log.push('playDispatched'),
			notifyCleanupFailed: () => {}
		}
	};
}

describe('AUTOPLAY-13565 handoff refuse and abandon', () => {
	it('[if] the follower never finishes loading [then] play is not started and the handoff fails with a named error, [else stop].', async () => {
		const fake = fakeSteps({ ready: false });
		await assert.rejects(
			handoff.runAutoPlayHandoff('next-1', fake.steps),
			(error) =>
				error.phase === 'commit' &&
				/did not finish loading within 6 s/.test(String(error.cause?.message ?? error.message)),
			'if a follower that never loads ends the handoff silently then the set stops with no reason, broken'
		);
		assert.ok(!fake.log.includes('play'));
		assert.ok(!fake.log.includes('primeFader'));
		assert.equal(fake.sleeps() * handoff.FOLLOWER_READY_POLL_MS, handoff.FOLLOWER_READY_WAIT_MS);
	});

	it('[if] the follower stems are still loading after the load [then] the handoff waits and plays, never abandons, [else stop].', async () => {
		const fake = fakeSteps({ stemsSettleAfter: 5 });
		const outcome = await handoff.runAutoPlayHandoff('next-1', fake.steps);
		assert.equal(
			outcome,
			'handed-off',
			'if stems loading abandons the handoff then a stems library goes silent, broken'
		);
		assert.equal(fake.sleeps(), 5);
		assert.ok(fake.log.includes('play'));
	});

	it('[if] the stems never settle [then] the full mix plays at the wait bound, [else stop].', async () => {
		const fake = fakeSteps({ stemsSettleAfter: Number.POSITIVE_INFINITY });
		const outcome = await handoff.runAutoPlayHandoff('next-1', fake.steps);
		assert.equal(outcome, 'handed-off');
		assert.ok(fake.log.includes('play'));
	});

	it('[if] AutoPlay is switched off while the handoff waits [then] nothing plays, [else stop].', async () => {
		const fake = fakeSteps({ stemsSettleAfter: 10, disarmOnSleep: 3 });
		const outcome = await handoff.runAutoPlayHandoff('next-1', fake.steps);
		assert.equal(outcome, 'abandoned-disarmed');
		assert.ok(!fake.log.includes('play'));
	});

	it('[if] AutoPlay is switched off mid-fade [then] crossfade cancel runs, [else stop].', async () => {
		const fake = fakeSteps({ disarmAfter: 'play' });
		const outcome = await handoff.runAutoPlayHandoff('next-1', fake.steps);
		assert.equal(outcome, 'abandoned-disarmed');
		assert.ok(fake.log.includes('crossfadeCancel'));
	});
});

test('[if] contextSecAtBarOffset is asked [then] plan-bars maps bar offsets on the anchor, [else stop].', () => {
	const down = planBars.downbeatsMsFromBeatTimes(beats(16));
	const at = planBars.contextSecAtBarOffset(
		{ context_sec: 10, position_ms: down[3], pitch: 1 },
		down,
		4
	);
	assert.ok(at > 10);
});

test('[if] the outgoing deck has no beat grid [then] the beat schedule is empty and the timed fade ends with the follower at its fader and the crossfader on its side, [else stop].', () => {
	assert.deepEqual(crossfade.buildAutoPlayCrossfadeSchedule(baseInput({ outgoing_beats: [] })), []);
	const timed = crossfade.buildAutoPlayTimedFadeSchedule({
		...baseInput(),
		crossfader: 0,
		now_context_sec: 50,
		remaining_ms: 15_000,
		bpm: 128
	});
	const inFader = timed.filter((step) => step.type === 'fader' && step.deck === 2);
	const outFader = timed.filter((step) => step.type === 'fader' && step.deck === 1);
	const xf = timed.filter((step) => step.type === 'crossfader');
	assert.equal(
		inFader.at(-1).value,
		1,
		'if the follower is left at the primed zero then it plays silent, broken'
	);
	assert.ok(outFader.at(-1).value < 1e-9);
	assert.equal(
		xf.at(-1).value,
		1,
		'if the crossfader stays on the outgoing side then the follower is silent, broken'
	);
	assert.ok(timed[0].at_context_sec > 50);
	const span = inFader.at(-1).at_context_sec - inFader[0].at_context_sec;
	assert.ok(
		Math.abs(span - 15) < 1e-6,
		"eight bars at 128 BPM is 15 s, the beat path's longest span"
	);
});

test('[if] little of the outgoing track is left [then] the timed fade fits inside it, never under 1 s, [else stop].', () => {
	assert.equal(crossfade.autoPlayTimedFadeSec(4_000, 128), 4);
	assert.equal(crossfade.autoPlayTimedFadeSec(200, 128), crossfade.AUTO_PLAY_TIMED_FADE_MIN_S);
	assert.equal(crossfade.autoPlayTimedFadeSec(null, null), 16, 'no tempo: eight bars at 120 BPM');
});
